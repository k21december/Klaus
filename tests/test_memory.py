"""Long-term memory (SQLite + vectors) and the per-run scratchpad."""

import json

import numpy as np

from klaus.core.agent import KlausAgent
from klaus.core.context import current_run_id
from klaus.core.memory import HashEmbedder, MemoryStore
from klaus.core.registry import WorkerRegistry
from klaus.core.schema import scopes_of
from klaus.workers.utility import UtilityWorker


def test_hash_embedder_is_deterministic_and_unit_length() -> None:
    a = HashEmbedder().embed(["My dentist is Dr. Okafor", ""])
    b = HashEmbedder().embed(["My dentist is Dr. Okafor", ""])
    assert np.array_equal(a, b)
    assert abs(float(np.linalg.norm(a[0])) - 1) < 1e-5
    assert float(np.linalg.norm(a[1])) == 0  # empty text: zero vector, no NaN


def test_search_ranks_the_matching_fact_first(tmp_path) -> None:
    store = MemoryStore(tmp_path / "m.db", HashEmbedder())
    store.add_many("u1", ["My dentist is Dr. Okafor on Elm Street",
                          "The wifi password at the cabin is pine-cone-42",
                          "Sam's birthday is March 3"])
    store.add("u2", "My dentist is Dr. Someone Else")
    hits = store.search("u1", "who is my dentist?", k=2)
    assert hits[0]["text"].startswith("My dentist is Dr. Okafor")
    assert len(hits) == 2 and hits[0]["score"] >= hits[1]["score"]
    assert all("Someone Else" not in h["text"] for h in store.search("u1", "dentist", k=5))


def test_rows_from_another_embedder_are_reembedded(tmp_path) -> None:
    path = tmp_path / "m.db"
    MemoryStore(path, HashEmbedder(64)).add("u", "parking spot is B12")
    store = MemoryStore(path, HashEmbedder(512))
    assert store.search("u", "parking spot")[0]["text"] == "parking spot is B12"
    rows = store._db.execute("SELECT embedder, length(vec) FROM memories").fetchall()
    assert rows == [("hash-512", 512 * 4)]


def test_recall_with_query_and_without(tmp_path) -> None:
    worker = UtilityWorker(MemoryStore(tmp_path / "m.db", HashEmbedder()))
    worker.run("remember", text="The gate code is 4471")
    worker.run("remember", text="Lunch with Priya on Friday")
    assert "4471" in worker.run("recall")
    out = worker.run("recall", query="what is the gate code", k=1)
    assert "4471" in out and "Priya" not in out


def test_old_json_notes_are_imported_once(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("KLAUS_STATE_DIR", str(tmp_path))
    (tmp_path / "notes-local.json").write_text(json.dumps([{"text": "old note", "at": ""}]))
    worker = UtilityWorker()
    assert "old note" in worker.run("recall")
    assert not (tmp_path / "notes-local.json").exists()
    assert (tmp_path / "notes-local.json.imported").exists()
    assert worker.memory.count("local") == 1


def test_scratchpad_is_per_run(tmp_path) -> None:
    worker = UtilityWorker(MemoryStore(tmp_path / "m.db", HashEmbedder()))
    token = current_run_id.set("run-a")
    worker.run("scratch_write", text="draft total 41")
    assert "draft total 41" in worker.run("scratch_read")
    current_run_id.reset(token)
    token = current_run_id.set("run-b")
    assert "empty" in worker.run("scratch_read")
    current_run_id.reset(token)


def test_agent_gives_each_run_its_own_scratchpad(tmp_path) -> None:
    worker = UtilityWorker(MemoryStore(tmp_path / "m.db", HashEmbedder()))
    registry = WorkerRegistry()
    registry.register(worker)

    class Planner:
        name = "test"

        def plan(self, goal, tools, history, blocked):
            if history:
                return []
            return [{"worker": "utility", "action": goal.split()[0], "args": {"text": "x"}}
                    if goal.startswith("scratch_write") else
                    {"worker": "utility", "action": "scratch_read", "args": {}}]

        def status(self):
            return {}

    agent = KlausAgent(registry=registry, planner=Planner())
    agent.handle_goal("scratch_write", run_id="r1")
    seen = []
    agent.handle_goal("read", run_id="r2", on_event=lambda e: seen.append(e))
    results = [e.data for e in seen if e.type == "tool_result"]
    assert results and "empty" in json.dumps(results)


def test_memory_writes_are_scope_write() -> None:
    schemas = UtilityWorker().schemas()
    assert scopes_of(schemas["remember"]) == {"write"}
    assert scopes_of(schemas["scratch_write"]) == {"write"}
    assert scopes_of(schemas["recall"]) == {"read"}
