"""Long-term memory: notes in SQLite with embedding vectors, cosine search in numpy.

STATUS: functional

``utility.remember`` writes here and ``utility.recall(query=...)`` searches
here. One row per note: user, text, time, the embedder that made the vector,
and the vector itself as a float32 BLOB. A search loads the user's vectors
into one numpy matrix and takes dot products with the (unit-length) query
vector. At hundreds or a few thousand notes per user that is a sub-millisecond
matrix product, so no vector database (and no extra service to run) is needed.
EXPLAIN.md, Phase 5 has the numbers.

Two embedders:

- ``HashEmbedder``: deterministic, offline, free. Word unigrams, bigrams and
  character trigrams hashed into 512 signed buckets (the "hashing trick").
  It matches shared words and word pieces, not meaning. The mock eval suite
  and tests use it.
- ``OpenAIEmbedder``: ``text-embedding-3-small`` (1536 dims), used when
  ``OPENAI_API_KEY`` is set, unless ``KLAUS_MEMORY_EMBEDDER=hash``.

Rows made by another embedder are re-embedded on the next search, so
switching backends never mixes vectors of different spaces.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from klaus.core.config import config
from klaus.core.pricing import cost_usd

_WORD = re.compile(r"[a-z0-9]+")


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> np.ndarray:
        """Return one unit-length float32 row per text."""
        ...


def _unit(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return (matrix / np.where(norms == 0, 1, norms)).astype(np.float32)


def _stem(word: str) -> str:
    # shortcut: crude suffix strip so "meetings"/"meeting" share a bucket; a real stemmer if recall needs it.
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


class HashEmbedder:
    """Feature hashing of words, word pairs and character trigrams. No model, no network."""

    def __init__(self, dim: int = 512) -> None:
        self.dim = dim
        self.name = f"hash-{dim}"

    def _features(self, text: str) -> list[tuple[str, float]]:
        words = [_stem(w) for w in _WORD.findall(text.lower())]
        feats = [(f"w:{w}", 1.0) for w in words]
        feats += [(f"b:{a}_{b}", 0.5) for a, b in zip(words, words[1:])]
        for w in words:
            padded = f"#{w}#"
            feats += [(f"c:{padded[i:i + 3]}", 0.3) for i in range(len(padded) - 2)]
        return feats

    def embed(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            for feat, weight in self._features(text):
                digest = hashlib.blake2b(feat.encode(), digest_size=8).digest()
                h = int.from_bytes(digest, "little")
                out[row, h % self.dim] += weight if (h >> 63) & 1 else -weight
        return _unit(out)


class OpenAIEmbedder:
    """``text-embedding-3-small``. Counts tokens and cost of every call."""

    def __init__(self, model: str = "text-embedding-3-small") -> None:
        from openai import OpenAI

        self.name = model
        self._client = OpenAI(api_key=config.require("OPENAI_API_KEY"), timeout=30.0)
        self.tokens = 0

    def embed(self, texts: list[str]) -> np.ndarray:
        resp = self._client.embeddings.create(model=self.name, input=texts)
        self.tokens += resp.usage.total_tokens
        return _unit(np.array([d.embedding for d in resp.data], dtype=np.float32))

    @property
    def cost_usd(self) -> float:
        return cost_usd(self.name, self.tokens, 0)


def default_embedder() -> Embedder:
    choice = (config.get("KLAUS_MEMORY_EMBEDDER") or "").lower()
    if choice == "openai" or (choice != "hash" and config.get("OPENAI_API_KEY")):
        return OpenAIEmbedder()
    return HashEmbedder()


class MemoryStore:
    """Per-user notes with vectors. ``path=":memory:"`` keeps it in RAM (evals, tests)."""

    def __init__(self, path: Path | str | None = None, embedder: Embedder | None = None) -> None:
        self.path = str(path or config.state_dir() / "memory.db")
        self._embedder = embedder
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS memories (id INTEGER PRIMARY KEY, user_id TEXT NOT NULL,"
            " text TEXT NOT NULL, at TEXT NOT NULL, embedder TEXT NOT NULL, vec BLOB NOT NULL)"
        )
        self._db.execute("CREATE INDEX IF NOT EXISTS memories_user ON memories(user_id)")
        self._db.commit()

    @property
    def embedder(self) -> Embedder:
        # Built on first use so a store that is only listed never needs an API key.
        if self._embedder is None:
            self._embedder = default_embedder()
        return self._embedder

    def add(self, user_id: str, text: str, at: str | None = None) -> int:
        return self.add_many(user_id, [text], at)[0]

    def add_many(self, user_id: str, texts: list[str], at: str | None = None) -> list[int]:
        at = at or datetime.now(timezone.utc).isoformat(timespec="seconds")
        vecs = self.embedder.embed(texts)
        with self._lock:
            ids = [
                self._db.execute(
                    "INSERT INTO memories (user_id, text, at, embedder, vec) VALUES (?,?,?,?,?)",
                    (user_id, text, at, self.embedder.name, vec.tobytes()),
                ).lastrowid
                for text, vec in zip(texts, vecs)
            ]
            self._db.commit()
        return ids

    def count(self, user_id: str) -> int:
        with self._lock:
            return self._db.execute(
                "SELECT COUNT(*) FROM memories WHERE user_id=?", (user_id,)).fetchone()[0]

    def recent(self, user_id: str, limit: int = 10) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, text, at FROM memories WHERE user_id=? ORDER BY id DESC LIMIT ?",
                (user_id, limit)).fetchall()
        return [{"id": i, "text": t, "at": a} for i, t, a in reversed(rows)]

    def search(self, user_id: str, query: str, k: int = 5) -> list[dict[str, Any]]:
        """Top ``k`` notes by cosine similarity to ``query``, best first."""
        self._reembed_stale(user_id)
        with self._lock:
            rows = self._db.execute(
                "SELECT id, text, at, vec FROM memories WHERE user_id=? ORDER BY id",
                (user_id,)).fetchall()
        if not rows:
            return []
        matrix = np.stack([np.frombuffer(r[3], dtype=np.float32) for r in rows])
        scores = matrix @ self.embedder.embed([query])[0]
        best = np.argsort(-scores, kind="stable")[:k]
        return [{"id": rows[i][0], "text": rows[i][1], "at": rows[i][2],
                 "score": round(float(scores[i]), 4)} for i in best]

    def _reembed_stale(self, user_id: str) -> None:
        name = self.embedder.name
        with self._lock:
            stale = self._db.execute(
                "SELECT id, text FROM memories WHERE user_id=? AND embedder<>?",
                (user_id, name)).fetchall()
        if not stale:
            return
        vecs = self.embedder.embed([t for _, t in stale])
        with self._lock:
            self._db.executemany(
                "UPDATE memories SET embedder=?, vec=? WHERE id=?",
                [(name, v.tobytes(), i) for (i, _), v in zip(stale, vecs)])
            self._db.commit()
