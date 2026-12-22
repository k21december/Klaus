#!/usr/bin/env python3
"""Retrieval eval for long-term memory: recall@1 and recall@5 per embedding backend.

Usage: python scripts/memory_eval.py [--backends hash,openai] [--out results/memory-<date>.json]

Seeds the facts in evals/memory/facts.json into a fresh in-RAM MemoryStore,
asks every query in evals/memory/queries.json and checks where the expected
fact ranks. recall@k = share of queries whose expected fact is in the top k.
The openai backend is skipped (and says so in the JSON) when OPENAI_API_KEY
is not set.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from klaus.core.memory import HashEmbedder, MemoryStore, OpenAIEmbedder  # noqa: E402

DATA = ROOT / "evals" / "memory"


def evaluate(embedder, facts: list[dict], queries: list[dict]) -> dict:
    store = MemoryStore(":memory:", embedder)
    ids = store.add_many("eval", [f["text"] for f in facts])
    fact_of_row = {row: f["id"] for row, f in zip(ids, facts)}
    per_query, latencies = [], []
    for q in queries:
        start = time.perf_counter()
        hits = store.search("eval", q["query"], k=len(facts))
        latencies.append(time.perf_counter() - start)
        ranked = [fact_of_row[h["id"]] for h in hits]
        rank = ranked.index(q["answer"]) + 1
        per_query.append({"id": q["id"], "rank": rank, "top1": ranked[0]})
    n = len(queries)
    latencies.sort()
    result = {
        "embedder": embedder.name,
        "recall_at_1": round(sum(r["rank"] <= 1 for r in per_query) / n, 4),
        "recall_at_5": round(sum(r["rank"] <= 5 for r in per_query) / n, 4),
        "mrr": round(sum(1 / r["rank"] for r in per_query) / n, 4),
        "query_p50_s": round(latencies[n // 2], 6),
        "per_query": per_query,
    }
    if isinstance(embedder, OpenAIEmbedder):
        result["embedding_tokens"] = embedder.tokens
        result["cost_usd"] = round(embedder.cost_usd, 6)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backends", default="hash,openai")
    parser.add_argument("--out", default=str(ROOT / "results" / f"memory-{date.today()}.json"))
    opts = parser.parse_args()
    facts = json.loads((DATA / "facts.json").read_text())
    queries = json.loads((DATA / "queries.json").read_text())
    report = {"date": str(date.today()), "n_facts": len(facts), "n_queries": len(queries),
              "git_sha": subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                                        capture_output=True, text=True).stdout.strip(),
              "backends": {}}
    for backend in opts.backends.split(","):
        if backend == "hash":
            report["backends"]["hash"] = evaluate(HashEmbedder(), facts, queries)
        elif backend == "openai":
            if not os.environ.get("OPENAI_API_KEY"):
                report["backends"]["openai"] = {"skipped": "live run not done: no key"}
                continue
            report["backends"]["openai"] = evaluate(OpenAIEmbedder(), facts, queries)
        else:
            parser.error(f"unknown backend {backend!r}")
    Path(opts.out).write_text(json.dumps(report, indent=1) + "\n")
    for name, r in report["backends"].items():
        print(name, {k: v for k, v in r.items() if k != "per_query"})
    print("wrote", opts.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
