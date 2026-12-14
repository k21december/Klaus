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
