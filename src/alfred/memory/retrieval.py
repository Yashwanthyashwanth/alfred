"""Plan, filter, retrieve in parallel, join on time, fuse with RRF.

Retrievers: BM25 (FTS5), attribute slots, dense text (optional). Reranking and the visual
re-check from the design come later; the evidence list keeps image refs so they can.
"""

from __future__ import annotations

import re
import time
from datetime import datetime

from .planner import QueryPlan, plan
from .store import Evidence, MemoryStore

RRF_K = 20          # small k: being the top match counts for more than being in many lists
PAST_CUES = re.compile(r"\b(remember|recall|back|ago|before|earlier|last time|once|used to|months?|years?)\b",
                       re.IGNORECASE)
RECENCY_TAU_S = 7 * 24 * 3600


class Embedder:
    """Optional multilingual sentence embedder (sentence-transformers)."""

    def __init__(self, model_name: str = "intfloat/multilingual-e5-small"):
        from sentence_transformers import SentenceTransformer
        self.model = SentenceTransformer(model_name)
        self.e5 = "e5" in model_name

    def embed(self, texts: list[str], query: bool = False):
        if self.e5:
            texts = [("query: " if query else "passage: ") + t for t in texts]
        return self.model.encode(texts, normalize_embeddings=True)


def rrf(rankings: list[list[Evidence]], k: int = RRF_K) -> list[Evidence]:
    scores: dict[tuple[str, int], float] = {}
    items: dict[tuple[str, int], Evidence] = {}
    for ranking in rankings:
        for rank, ev in enumerate(ranking):
            key = (ev.kind, ev.id)
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank + 1)
            items.setdefault(key, ev)
    fused = []
    for key, s in scores.items():
        ev = items[key]
        ev.score = s
        fused.append(ev)
    fused.sort(key=lambda e: -e.score)
    return fused


class Retriever:
    def __init__(self, store: MemoryStore, embedder: Embedder | None = None, semantic=None):
        self.store = store
        self.embedder = embedder
        self.semantic = semantic        # memory.semantic.SemanticIndex (per-model vectors)

    def index(self, kind: str, item_id: int, ts: float, text: str) -> None:
        if self.embedder and text:
            self.store.put_embedding(kind, item_id, ts, self.embedder.embed([text])[0])

    def _semantic(self, q: QueryPlan) -> list[list[Evidence]]:
        if self.semantic is None:
            return []
        out = []
        for ranking in self.semantic.search(q.text, q.t0, q.t1):
            evs = []
            for kind, iid, sim in ranking:
                ev = self.store.get_item(kind, iid)
                if ev:
                    ev.score = sim
                    evs.append(ev)
            out.append(evs)
        return out

    def _dense(self, q: QueryPlan, limit: int = 50) -> list[Evidence]:
        if not self.embedder:
            return []
        keys, mat = self.store.all_embeddings(q.t0, q.t1)
        if not keys:
            return []
        qv = self.embedder.embed([q.text], query=True)[0]
        sims = mat @ qv / ((mat ** 2).sum(1) ** 0.5 + 1e-9)
        out = []
        for i in sims.argsort()[::-1][:limit]:
            kind, item_id, _ = keys[i]
            ev = self.store.get_item(kind, item_id)
            if ev:
                ev.score = float(sims[i])
                out.append(ev)
        return out

    def search(self, question: str, top_k: int = 8, now: datetime | None = None) -> list[Evidence]:
        q = plan(question, now)
        bm25 = self.store.search_text(q.text, q.t0, q.t1)
        slots = self.store.search_slots(q.slots, q.t0, q.t1)
        dense = self._dense(q)

        # temporal join: what was seen around the best-matching moments of speech
        joined: list[Evidence] = []
        if q.visual:
            for ev in [e for e in bm25 if e.kind == "utterance"][:3]:
                joined += self.store.window(ev.ts, 120)

        fused = rrf([r for r in (slots, bm25, dense, joined, *self._semantic(q)) if r])
        reminiscing = bool(PAST_CUES.search(question))
        now_ts = (now or datetime.now().astimezone()).timestamp()
        for ev in fused:
            # no time named and not reminiscing: prefer recent memories a little
            if not q.has_time and not reminiscing:
                ev.score *= 0.85 + 0.15 * pow(2.718, -(now_ts - ev.ts) / RECENCY_TAU_S)
            if ev.kind == "fact":
                ev.score *= 1.5              # Yashwanth's own corrections outrank everything
            elif ev.kind == "action":
                ev.score *= 1.2              # what Alfred did is usually what's being asked about
        fused.sort(key=lambda e: -e.score)
        # identical lines (the same request said many times) shouldn't crowd out everything else
        seen, unique = set(), []
        for ev in fused:
            key = ev.text.strip().lower()
            if key not in seen:
                seen.add(key)
                unique.append(ev)
        fused = unique
        return fused[:top_k]


def format_evidence(evs: list[Evidence]) -> str:
    if not evs:
        return ""
    lines = ["MEMORY (from Alfred's own records; cite times when you use them):"]
    for e in sorted(evs, key=lambda e: e.ts):
        when = time.strftime("%a %d %b %H:%M", time.localtime(e.ts))
        lines.append(f"- [{when}] {e.text}")
    return "\n".join(lines)
