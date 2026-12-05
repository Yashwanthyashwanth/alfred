"""Meaning-based memory search, with every vector tagged by the model that made it.

Source of truth is always the original text (utterances, frame captions, actions, facts, session
summaries). Vectors are a disposable index on top, stored per model in `vec`, so:

* vectors from different models never mix: a query is embedded with the same model it's
  compared against, and each model's results are fused afterwards;
* offline, the local GPU model (multilingual-e5-small) indexes new memories immediately; when
  Gemini is reachable again it catches up on everything it hasn't embedded yet, automatically;
* any model's vectors can be dropped and rebuilt from the text at any time (`alfred memory`).
"""

from __future__ import annotations

import os
import threading
import time

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS vec (
    kind TEXT NOT NULL,          -- utterance | frame | action | fact
    item_id INTEGER NOT NULL,
    model TEXT NOT NULL,         -- e.g. gemini-embedding-2@768, e5-small@384
    ts REAL NOT NULL,
    dim INTEGER NOT NULL,
    scale REAL NOT NULL,         -- int8 quantisation: v ~= q * scale
    data BLOB NOT NULL,
    created REAL NOT NULL,
    PRIMARY KEY (kind, item_id, model)
);
CREATE INDEX IF NOT EXISTS vec_model_ts ON vec(model, ts);
"""

# what gets embedded, per kind: (sql returning id, ts, text) for items with no vector yet
SOURCES = {
    "utterance": "SELECT u.id, u.ts_start, u.speaker || ': ' || u.text FROM utterance u "
                 "WHERE NOT EXISTS (SELECT 1 FROM vec v WHERE v.kind='utterance' AND v.item_id=u.id AND v.model=?) "
                 "AND length(u.text) > 3",
    "frame": "SELECT f.id, f.ts, f.caption FROM frame f WHERE f.caption IS NOT NULL AND "
             "NOT EXISTS (SELECT 1 FROM vec v WHERE v.kind='frame' AND v.item_id=f.id AND v.model=?)",
    "action": "SELECT a.id, a.ts, a.text FROM memory_action a WHERE "
              "NOT EXISTS (SELECT 1 FROM vec v WHERE v.kind='action' AND v.item_id=a.id AND v.model=?)",
    "fact": "SELECT f.id, f.ts, f.text FROM fact f WHERE f.active = 1 AND "
            "NOT EXISTS (SELECT 1 FROM vec v WHERE v.kind='fact' AND v.item_id=f.id AND v.model=?)",
}


class GeminiEmbedder:
    def __init__(self, model: str = "gemini-embedding-2", dim: int = 768, usage=None):
        self.model, self.dim, self.usage = model, dim, usage
        self.name = f"{model}@{dim}"
        self._client = None

    def embed(self, texts: list[str], query: bool = False) -> np.ndarray:
        from google import genai
        from google.genai import types
        if self._client is None:
            self._client = genai.Client(api_key=os.environ["GEMINI_API_KEY"],
                                        http_options={"timeout": 20_000, "retry_options": {"attempts": 1}})
        pre = "task: search result | query: " if query else "title: none | text: "
        out = []
        for i in range(0, len(texts), 100):
            chunk = texts[i:i + 100]
            r = self._client.models.embed_content(
                model=self.model, contents=[types.Content(parts=[types.Part(text=pre + t[:6000])]) for t in chunk],
                config=types.EmbedContentConfig(
                    output_dimensionality=self.dim,
                    # a search shouldn't wait long on the network; the local model answers meanwhile
                    http_options=types.HttpOptions(timeout=2500 if query else 20000)))
            out += [e.values for e in r.embeddings]
            if self.usage is not None:
                from ..usage import Tokens
                self.usage.record("gemini", self.model, "embed_query" if query else "embed",
                                  Tokens(in_text=sum(len(t) // 4 for t in chunk)),
                                  request=f"{len(chunk)} item(s)")
        v = np.asarray(out, np.float32)
        return v / (np.linalg.norm(v, axis=1, keepdims=True) + 1e-9)


class LocalEmbedder:
    """multilingual-e5-small on the GPU (or CPU): ~470 MB, covers Kannada."""

    def __init__(self, model: str = "intfloat/multilingual-e5-small"):
        self.model_name = model
        self.name = "e5-small@384"
        self._m = None
        self._lock = threading.Lock()

    def embed(self, texts: list[str], query: bool = False) -> np.ndarray:
        with self._lock:
            if self._m is None:
                import torch
                from sentence_transformers import SentenceTransformer
                self._m = SentenceTransformer(self.model_name,
                                              device="cuda" if torch.cuda.is_available() else "cpu")
            pre = "query: " if query else "passage: "
            return np.asarray(self._m.encode([pre + t for t in texts], normalize_embeddings=True,
                                             batch_size=64), np.float32)


def _q8(v: np.ndarray) -> tuple[float, bytes]:
    scale = float(np.abs(v).max() / 127.0) or 1.0
    return scale, np.clip(np.round(v / scale), -127, 127).astype(np.int8).tobytes()


def build_semantic(alfred, cfg):
    """Gemini Embedding 2 (if there's a key) + the local model as offline backup."""
    import os as _os
    primary = GeminiEmbedder(cfg.get("memory.gemini_embedding_model", "gemini-embedding-2"),
                             int(cfg.get("memory.gemini_embedding_dim", 768)), alfred.usage) \
        if _os.environ.get("GEMINI_API_KEY") and cfg.get("memory.use_gemini_embeddings", True) else None
    idx = SemanticIndex(alfred.store, primary, LocalEmbedder())
    alfred.semantic = idx
    alfred.retriever.semantic = idx
    return idx


def start_indexer(idx, every_s: float = 15.0) -> threading.Thread:
    def loop():
        while True:
            try:
                while idx.step():       # keep going while there's a backlog
                    pass
            except Exception as e:
                idx.last_error = str(e)
            time.sleep(every_s)
    t = threading.Thread(target=loop, daemon=True, name="memory-indexer")
    t.start()
    return t


class SemanticIndex:
    def __init__(self, store, primary=None, fallback=None):
        self.store = store
        self.primary = primary          # GeminiEmbedder (better), may be offline
        self.fallback = fallback        # LocalEmbedder (always available)
        self.offline_until = 0.0
        self.last_error = ""
        with store._lock, store.conn:
            store.conn.executescript(SCHEMA)

    @property
    def models(self):
        return [m for m in (self.primary, self.fallback) if m is not None]

    def _online(self) -> bool:
        return self.primary is not None and time.time() >= self.offline_until

    # ---- indexing -----------------------------------------------------------------------

    def pending(self, model_name: str, limit: int = 200) -> list[tuple[str, int, float, str]]:
        out = []
        with self.store._lock:
            for kind, sql in SOURCES.items():
                try:
                    rows = self.store.conn.execute(sql + " LIMIT ?", (model_name, limit)).fetchall()
                except Exception:
                    continue   # table not created yet (e.g. no facts)
                out += [(kind, r[0], r[1], r[2]) for r in rows if r[2]]
        return out[:limit]

    def _put(self, model_name: str, items, vecs: np.ndarray) -> None:
        now = time.time()
        with self.store._lock, self.store.conn:
            for (kind, iid, ts, _), v in zip(items, vecs):
                scale, data = _q8(v)
                self.store.conn.execute(
                    "INSERT OR REPLACE INTO vec(kind, item_id, model, ts, dim, scale, data, created) "
                    "VALUES (?,?,?,?,?,?,?,?)", (kind, iid, model_name, ts, len(v), scale, data, now))

    def step(self, batch: int = 50) -> dict:
        """Embed what's missing: local always; Gemini when online (catching up on old items)."""
        done = {}
        for m in self.models:
            if m is self.primary and not self._online():
                continue
            items = self.pending(m.name, batch)
            if not items:
                continue
            try:
                vecs = m.embed([t for *_, t in items])
                self._put(m.name, items, vecs)
                done[m.name] = len(items)
            except Exception as e:
                self.last_error = f"{m.name}: {e}"
                if m is self.primary:
                    # quota/rate limit or no internet: local vectors cover it meanwhile
                    self.offline_until = time.time() + (60 if "429" in str(e) else 300)
        return done

    # ---- searching ----------------------------------------------------------------------

    def search(self, query: str, t0: float | None = None, t1: float | None = None,
               kinds: tuple[str, ...] | None = None, limit: int = 40) -> list[list[tuple[str, int, float]]]:
        """One ranked list per model: [(kind, id, similarity)], to be fused by the caller."""
        rankings = []
        for m in self.models:
            if m is self.primary and not self._online():
                continue
            with self.store._lock:
                sql = "SELECT kind, item_id, scale, data FROM vec WHERE model = ? AND ts BETWEEN ? AND ?"
                args = [m.name, t0 or 0.0, t1 or 1e12]
                if kinds:
                    sql += f" AND kind IN ({','.join('?' * len(kinds))})"
                    args += list(kinds)
                rows = self.store.conn.execute(sql, args).fetchall()
            if not rows:
                continue
            try:
                qv = m.embed([query], query=True)[0]
            except Exception as e:
                self.last_error = f"{m.name}: {e}"
                if m is self.primary:
                    self.offline_until = time.time() + 300
                continue
            mat = np.stack([np.frombuffer(r[3], np.int8).astype(np.float32) * r[2] for r in rows])
            sims = mat @ qv
            order = sims.argsort()[::-1][:limit]
            best = float(sims[order[0]])
            # only things that are actually close in meaning get a vote in the fusion
            keep = [i for i in order if sims[i] > 0 and sims[i] >= best - 0.25]
            rankings.append([(rows[i][0], rows[i][1], float(sims[i])) for i in keep])
        return rankings

    # ---- maintenance --------------------------------------------------------------------

    def stats(self) -> dict:
        with self.store._lock:
            per = dict(self.store.conn.execute("SELECT model, COUNT(*) FROM vec GROUP BY model").fetchall())
        totals = {}
        for m in self.models:
            totals[m.name] = {"vectors": per.get(m.name, 0), "missing": len(self.pending(m.name, 100000))}
        for name, n in per.items():
            totals.setdefault(name, {"vectors": n, "missing": None})   # models no longer in use
        return {"models": totals, "gemini_online": self._online(), "last_error": self.last_error}

    def drop(self, model_name: str) -> int:
        """Delete one model's vectors (the text stays; they can be rebuilt)."""
        with self.store._lock, self.store.conn:
            return self.store.conn.execute("DELETE FROM vec WHERE model = ?", (model_name,)).rowcount

    def reembed(self, model_name: str) -> int:
        """Drop and let the background indexer rebuild them from the original text."""
        n = self.drop(model_name)
        if self.primary is not None and model_name == self.primary.name:
            self.offline_until = 0.0
        return n
