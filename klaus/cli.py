"""``klaus`` command line: run one goal, or run the eval suite.

STATUS: functional

    klaus run "What is 17 * 23?"            # non-owner policy (utility, templates)
    klaus run --owner "brief my inbox"      # every tool, like DISCORD_OWNER_ID
    klaus eval                              # mock suite, demo planner, offline
    klaus eval --planner openai --suite all --repeat 2
    klaus worker --name utility --url http://127.0.0.1:8000   # remote worker process
    klaus worker --queue --pool 4           # queue consumers (KLAUS_REDIS_URL)
    klaus trace <run_id>                    # replay a run from its trace
    klaus mcp-serve [--owner]               # Klaus's workers as MCP tools on stdio

The CLI is the Discord stand-in inside docker compose: same KlausAgent,
same policy gate, no bot token needed.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def _run(args: argparse.Namespace) -> int:
    from klaus.core.agent import KlausAgent
    from klaus.core.policy import policy_for

    if args.planner:
        os.environ["KLAUS_PLANNER"] = args.planner
    agent = KlausAgent()
    print(agent.handle_goal(args.goal, tool_policy=policy_for(args.owner)))
    return 0


def _eval(args: argparse.Namespace) -> int:
    from evals import runner
    from klaus.core.planner import DemoPlanner, OpenAIPlanner

    model = args.model or os.environ.get("KLAUS_EVAL_MODEL") or "gpt-4o-mini"
    budget = float(os.environ.get("KLAUS_EVAL_BUDGET_USD") or 2)
    judge = None
    if args.planner == "openai":
        if not os.environ.get("OPENAI_API_KEY"):
            print("klaus eval --planner openai needs OPENAI_API_KEY.", file=sys.stderr)
            return 2
        from evals.scorer import openai_judge

        planner = OpenAIPlanner(model=model, temperature=0)
        judge = openai_judge()
    else:
        planner = DemoPlanner()

    suites = ["mock", "live"] if args.suite == "all" else [args.suite]
    tasks = [t for s in suites for t in runner.load_tasks(s, args.tasks)]
    if not tasks:
        print(f"No tasks match {args.tasks!r}.", file=sys.stderr)
        return 2

    def progress(row: dict) -> None:
        mark = "ok  " if row["success"] else "FAIL"
        print(f"{mark} {row['id']:<44} steps={row['steps']} "
              f"tok={row['tokens_in']}/{row['tokens_out']} {row['latency_s']:.2f}s", flush=True)

    report = runner.run_eval(
        tasks, planner, repeat=args.repeat, budget_usd=budget, judge=judge,
        meta={"suite": args.suite, "date": __import__("datetime").date.today().isoformat(),
              "git_sha": runner.git_sha(), "tasks_glob": args.tasks},
        progress=progress,
        # One JSONL trace per task run, committed next to the report.
        trace_dir=Path(args.out) / "traces" / runner.report_name(args.suite, planner.name,
                                                                 args.label),
    )
    path = runner.write_report(report, Path(args.out), args.suite, planner.name, args.label)
    print(runner.markdown(report))
    print(f"wrote {path} and {path.with_suffix('.md')}")
    return 0


def _queue_worker(args: argparse.Namespace) -> int:
    import importlib
    import signal
    import threading

    from klaus.core import tracing
    from klaus.workers.queue import serve_pool

    tracing.setup("klaus-worker")
    if args.registry:
        module, _, func = args.registry.partition(":")
        registry = getattr(importlib.import_module(module), func or "registry")()
    else:
        from klaus.core.registry import WorkerRegistry

        registry = WorkerRegistry()
        registry.auto_register()
    stop = threading.Event()
    # SIGTERM/SIGINT: stop reading, let each consumer finish and ack its task.
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    consumers = serve_pool(registry, args.pool, stop=stop, visibility_s=args.visibility,
                           max_deliveries=args.max_deliveries)
    print(f"queue worker exiting: {sum(c.handled for c in consumers)} tasks handled", flush=True)
    return 0


def _worker(args: argparse.Namespace) -> int:
    import importlib
    import logging
    import signal

    from klaus.workers.remote import serve

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
    if args.queue:
        return _queue_worker(args)
    if not (args.name and args.url):
        print("klaus worker needs --name and --url (or --queue).", file=sys.stderr)
        return 2
    try:
        worker = importlib.import_module(f"klaus.workers.{args.name}").worker
    except (ImportError, AttributeError):
        print(f"No built-in worker named {args.name!r}.", file=sys.stderr)
        return 2
    # SIGTERM -> normal exit, so serve() deregisters on the way out.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        serve(worker, app_url=args.url, token=os.environ.get("KLAUS_WORKER_TOKEN", ""),
              name=args.register_as, host=args.host, port=args.port, advertise=args.advertise)
    except KeyboardInterrupt:
        pass
    return 0


def _trace(args: argparse.Namespace) -> int:
    from klaus.core import tracing

    path = tracing.find_trace(args.run_id, Path(args.dir) if args.dir else None)
    if path is None:
        print(f"No trace for {args.run_id!r} under {args.dir or 'KLAUS_TRACE_DIR and '
              'results/traces'}.", file=sys.stderr)
        return 1
    spans = sorted(tracing.read_trace(path), key=lambda span: span["start_ns"])
    if args.run_id != path.stem:
        # A run id (eval task, web task) inside a file: keep only that run's trace.
        spans = [s for s in spans if s["trace_id"] == path.stem]
    print(tracing.render_replay(tracing.replay(spans)))
    print(f"(from {path})")
    return 0


def _mcp_serve(args: argparse.Namespace) -> int:
    import logging

    from klaus.mcp_server import serve

    # stdout carries the MCP protocol; logs go to stderr only.
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    serve(owner=args.owner)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="klaus", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="Run one goal and print the answer.")
    run.add_argument("goal")
    run.add_argument("--owner", action="store_true", help="Use the owner policy (all tools).")
    run.add_argument("--planner", choices=("auto", "demo", "openai"),
                     help="Override KLAUS_PLANNER for this run.")
    run.set_defaults(func=_run)

    ev = sub.add_parser("eval", help="Run the eval suite and write results/.")
    ev.add_argument("--planner", choices=("demo", "openai"), default="demo")
    ev.add_argument("--model", help="OpenAI model (default KLAUS_EVAL_MODEL or gpt-4o-mini).")
    ev.add_argument("--suite", choices=("mock", "live", "all", "custom", "web"), default="mock",
                    help="mock: tasks on mock workers (evals/tasks); live: real read-only workers; all: both;"
                         " web: the real browser worker on offline fixture sites (evals/web).")
    ev.add_argument("--repeat", type=int, default=1)
    ev.add_argument("--tasks", default="*", help="Glob on task id or file name.")
    ev.add_argument("--label", default="", help="Suffix for the results file name.")
    ev.add_argument("--out", default="results")
    ev.set_defaults(func=_eval)

    wk = sub.add_parser("worker", help="Serve one built-in worker as a remote worker.")
    wk.add_argument("--name", help="Built-in worker module, e.g. utility.")
    wk.add_argument("--url", help="Klaus app URL, e.g. http://127.0.0.1:8000.")
    wk.add_argument("--queue", action="store_true",
                    help="Consume tool tasks from the Redis queue (KLAUS_REDIS_URL).")
    wk.add_argument("--pool", type=int, default=1, help="Queue consumers in this process.")
    wk.add_argument("--registry", help="module:function returning the WorkerRegistry to "
                    "execute on (default: every built-in worker).")
    wk.add_argument("--visibility", type=float, default=30.0,
                    help="Seconds without a heartbeat before another consumer reclaims a task.")
    wk.add_argument("--max-deliveries", type=int, default=3,
                    help="Deliveries before a task goes to the dead-letter stream.")
    wk.add_argument("--register-as", help="Registry name (default --name). In-process "
                    "worker names are taken, so use another name against a full app.")
    wk.add_argument("--host", default="127.0.0.1", help="Bind address for /run.")
    wk.add_argument("--port", type=int, default=0, help="Port for /run (0 = any free port).")
    wk.add_argument("--advertise", help="Callback URL the app should use (default http://host:port).")
    wk.set_defaults(func=_worker)

    tr = sub.add_parser("trace", help="Replay a run step by step from its trace.")
    tr.add_argument("run_id", help="Trace id, eval run id (e.g. st01_calc-r1) or web task id.")
    tr.add_argument("--dir", help="Trace folder (default: KLAUS_TRACE_DIR, then results/traces).")
    tr.set_defaults(func=_trace)

    ms = sub.add_parser("mcp-serve", help="Expose workers as MCP tools over stdio.")
    ms.add_argument("--owner", action="store_true",
                    help="Expose every worker (default: the non-owner allow-list).")
    ms.set_defaults(func=_mcp_serve)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
