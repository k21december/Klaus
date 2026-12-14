"""OpenTelemetry tracing: one trace per run, spans for LLM and tool calls.

STATUS: functional

Spans go to JSONL files, one file per trace: ``<KLAUS_TRACE_DIR>/<trace_id>.jsonl``
(default ``state/traces``). The directory is read at export time, so the
eval runner can point a run at ``results/traces/<run>/``. Spans are written
synchronously (SimpleSpanProcessor): when ``handle_goal`` returns, its trace
is on disk, which the cost reconciliation and ``klaus trace`` rely on.
If ``OTEL_EXPORTER_OTLP_ENDPOINT`` is set, spans also go to that collector.

Span names: ``klaus.run`` (root of a goal), ``eval.task`` (root of an eval
task: the run plus the judge), ``llm.<purpose>`` and ``tool.<worker>.<action>``,
``queue.execute`` (worker side, joined to the caller's trace through the
``traceparent`` field of the queue message).
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

from opentelemetry import context as otel_context
from opentelemetry import propagate, trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)

_lock = threading.Lock()
_ready = False


def trace_dir() -> Path:
    raw = os.environ.get("KLAUS_TRACE_DIR")
    if raw:
        return Path(raw)
    from klaus.core.config import state_dir

    return state_dir() / "traces"


def _hex(value: int, width: int) -> str:
    return format(value, f"0{width}x")


def span_record(span: ReadableSpan) -> dict[str, Any]:
    ctx = span.get_span_context()
    start, end = span.start_time or 0, span.end_time or 0
    return {
        "trace_id": _hex(ctx.trace_id, 32),
        "span_id": _hex(ctx.span_id, 16),
        "parent_id": _hex(span.parent.span_id, 16) if span.parent else None,
        "name": span.name,
        "start_ns": start,
        "end_ns": end,
        "duration_ms": round((end - start) / 1e6, 3),
        "status": span.status.status_code.name,
        "attributes": dict(span.attributes or {}),
        "events": [
            {"name": e.name, "time_ns": e.timestamp, "attributes": dict(e.attributes or {})}
            for e in span.events
        ],
        "resource": span.resource.attributes.get("service.name"),
    }


class JsonlSpanExporter(SpanExporter):
    """Append each finished span as one JSON line to its trace's file."""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        try:
            folder = trace_dir()
            folder.mkdir(parents=True, exist_ok=True)
            with self._lock:
                for span in spans:
                    record = span_record(span)
                    # O_APPEND line writes: queue workers in other processes
                    # append to the same trace file safely.
                    with open(folder / f"{record['trace_id']}.jsonl", "a") as fh:
                        fh.write(json.dumps(record, default=str) + "\n")
        except OSError:
            return SpanExportResult.FAILURE
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        pass


def setup(service: str = "klaus") -> None:
    """Install the tracer provider once per process. KLAUS_TRACING=0 turns it off."""
    global _ready
    with _lock:
        if _ready:
            return
        _ready = True
        if os.environ.get("KLAUS_TRACING", "1").strip().lower() in {"0", "false", "no", "off"}:
            return
        provider = TracerProvider(resource=Resource.create({"service.name": service}))
        provider.add_span_processor(SimpleSpanProcessor(JsonlSpanExporter()))
        if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        trace.set_tracer_provider(provider)


def tracer() -> trace.Tracer:
    setup()
    return trace.get_tracer("klaus")


def current_trace_id() -> str:
    ctx = trace.get_current_span().get_span_context()
    return _hex(ctx.trace_id, 32) if ctx.is_valid else ""


def inject_context() -> dict[str, str]:
    """W3C ``traceparent`` (and ``tracestate``) for the current span, for a queue message."""
    carrier: dict[str, str] = {}
    propagate.inject(carrier)
    return carrier


def extract_context(fields: dict[str, str]) -> otel_context.Context:
    return propagate.extract(fields)


def llm_span(row: dict[str, Any], error: str = "") -> None:
    """Mark the current LLM span with one usage row (the same row the eval sums)."""
    span = trace.get_current_span()
    span.set_attribute("llm.model", str(row.get("model") or ""))
    span.set_attribute("llm.purpose", str(row.get("purpose") or ""))
    span.set_attribute("llm.tokens_in", int(row.get("tokens_in") or 0))
    span.set_attribute("llm.tokens_out", int(row.get("tokens_out") or 0))
    span.set_attribute("llm.cost_usd", float(row.get("cost_usd") or 0.0))
    if error:
        span.set_attribute("klaus.error", error)


def read_trace(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def find_trace(run_id: str, folder: Path | None = None) -> Path | None:
    """The trace file for a trace id or a ``klaus.run_id`` attribute, searched recursively."""
    roots = [folder] if folder else [trace_dir(), Path("results") / "traces"]
    for root in roots:
        if not root.exists():
            continue
        direct = list(root.rglob(f"{run_id}.jsonl"))
        if direct:
            return direct[0]
        needle = f'"klaus.run_id": "{run_id}"'
        for path in sorted(root.rglob("*.jsonl")):
            if needle in path.read_text():
                return path
    return None


def iter_cost(spans: list[dict[str, Any]]) -> Iterator[float]:
    for span in spans:
        cost = span["attributes"].get("llm.cost_usd")
        if cost is not None:
            yield float(cost)


def trace_totals(folder: Path) -> dict[str, Any]:
    """Sum LLM cost and tokens over every trace file in ``folder`` (eval reconciliation)."""
    totals: dict[str, Any] = {"traces": 0, "llm_spans": 0, "cost_usd": 0.0,
                              "tokens_in": 0, "tokens_out": 0}
    for path in sorted(Path(folder).glob("*.jsonl")):
        totals["traces"] += 1
        for span in read_trace(path):
            attrs = span["attributes"]
            if "llm.cost_usd" in attrs:
                totals["llm_spans"] += 1
                totals["cost_usd"] += float(attrs["llm.cost_usd"])
                totals["tokens_in"] += int(attrs.get("llm.tokens_in", 0))
                totals["tokens_out"] += int(attrs.get("llm.tokens_out", 0))
    return totals


def replay(spans: list[dict[str, Any]]) -> dict[str, Any]:
    """Turn a trace into the ordered steps of a run, for ``klaus trace`` and the run viewer.

    LLM and tool calls come from their spans (tokens, cost, args, result,
    error, retries, queue wait); plans, reflections, denied steps and the
    final answer come from the ``klaus.event`` events on the run span.
    """
    steps: list[dict[str, Any]] = []
    root = next((s for s in spans if s["parent_id"] is None), spans[0] if spans else None)
    for span in spans:
        a = span["attributes"]
        if span["name"].startswith("llm."):
            steps.append({
                "kind": "llm", "t": span["start_ns"], "purpose": a.get("llm.purpose", ""),
                "model": a.get("llm.model", ""), "tokens_in": a.get("llm.tokens_in", 0),
                "tokens_out": a.get("llm.tokens_out", 0), "cost_usd": a.get("llm.cost_usd", 0.0),
                "duration_ms": span["duration_ms"], "error": a.get("klaus.error", ""),
            })
        elif span["name"].startswith("tool."):
            wait = next((c["attributes"].get("klaus.queue_wait_s") for c in spans
                         if c["parent_id"] == span["span_id"] and c["name"] == "queue.execute"),
                        a.get("klaus.queue_wait_s"))
            steps.append({
                "kind": "tool", "t": span["start_ns"], "worker": a.get("klaus.worker", ""),
                "action": a.get("klaus.action", ""), "args": json.loads(a.get("klaus.args") or "{}"),
                "status": a.get("klaus.status", ""), "result": a.get("klaus.result", ""),
                "error": a.get("klaus.error", ""), "retries": a.get("klaus.retries", 0),
                "duration_ms": span["duration_ms"], "queue_wait_s": wait,
            })
        elif span["name"] == "klaus.run":
            for event in span.get("events", []):
                kind = event["attributes"].get("type")
                data = json.loads(event["attributes"].get("data") or "{}")
                base = {"kind": kind, "t": event["time_ns"]}
                if kind == "plan":
                    steps.append({**base, "round": data.get("round"), "steps": data.get("steps", [])})
                elif kind == "reflect":
                    steps.append({**base, "observed": data.get("observed", ""),
                                  "next": data.get("next", "")})
                elif kind == "tool_result" and "not available on this account" in str(
                        data.get("error", "")):
                    steps.append({**base, "kind": "tool", "worker": data.get("worker", ""),
                                  "action": data.get("action", ""), "args": {},
                                  "status": "denied", "result": "", "error": data["error"],
                                  "retries": 0, "duration_ms": 0, "queue_wait_s": None})
                elif kind == "final":
                    steps.append({**base, "answer": data.get("result", ""),
                                  "successes": data.get("successes", 0),
                                  "total": data.get("total", 0),
                                  "latency_ms": data.get("latency_ms", 0)})
                elif kind == "error":
                    steps.append({**base, "message": data.get("message", "")})
    steps.sort(key=lambda step: step["t"])
    llm = [s for s in steps if s["kind"] == "llm"]
    attrs = root["attributes"] if root else {}
    return {
        "trace_id": root["trace_id"] if root else "",
        "run_id": attrs.get("klaus.run_id", ""),
        "goal": next((s["attributes"].get("klaus.goal") for s in spans
                      if s["name"] == "klaus.run"), ""),
        "steps": steps,
        "totals": {
            "llm_calls": len(llm),
            "tokens_in": sum(int(s["tokens_in"]) for s in llm),
            "tokens_out": sum(int(s["tokens_out"]) for s in llm),
            "cost_usd": sum(float(s["cost_usd"]) for s in llm),
            "tool_calls": sum(1 for s in steps if s["kind"] == "tool"),
            "duration_ms": root["duration_ms"] if root else 0,
        },
    }


def render_replay(run: dict[str, Any]) -> str:
    """Plain-text replay for the terminal."""
    lines = [f"run {run['run_id']}  trace {run['trace_id']}", f"goal: {run['goal']}", ""]
    for n, s in enumerate(run["steps"], 1):
        kind = s["kind"]
        if kind == "llm":
            err = f"  ERROR {s['error']}" if s["error"] else ""
            lines.append(f"{n:>3}. llm {s['purpose']:<9} {s['model']}  in={s['tokens_in']} "
                         f"out={s['tokens_out']}  ${s['cost_usd']:.6f}  {s['duration_ms']:.0f} ms{err}")
        elif kind == "plan":
            calls = ", ".join(f"{p['worker']}.{p['action']}" for p in s["steps"]) or "(no steps)"
            lines.append(f"{n:>3}. plan round {s['round']}: {calls}")
        elif kind == "tool":
            args = json.dumps(s["args"])[:200]
            extra = f"  retries={s['retries']}" if s["retries"] else ""
            if s.get("queue_wait_s") is not None:
                extra += f"  queue_wait={float(s['queue_wait_s']):.3f}s"
            lines.append(f"{n:>3}. tool {s['worker']}.{s['action']} {args}  -> {s['status']}  "
                         f"{s['duration_ms']:.0f} ms{extra}")
            body = s["result"] if s["status"] == "success" else s["error"]
            if body:
                lines.append("       " + body.replace("\n", " ")[:300])
        elif kind == "reflect":
            lines.append(f"{n:>3}. reflect: saw {s['observed'][:150]!r}; next {s['next'][:150]!r}")
        elif kind == "final":
            lines.append(f"{n:>3}. final ({s['successes']}/{s['total']} steps ok, "
                         f"{s['latency_ms']} ms): {s['answer'][:400]}")
        elif kind == "error":
            lines.append(f"{n:>3}. error: {s['message'][:400]}")
    t = run["totals"]
    lines += ["", f"total: {t['llm_calls']} LLM calls, {t['tokens_in']} in / {t['tokens_out']} out "
                  f"tokens, ${t['cost_usd']:.6f}; {t['tool_calls']} tool calls; "
                  f"{t['duration_ms']:.0f} ms"]
    return "\n".join(lines)
