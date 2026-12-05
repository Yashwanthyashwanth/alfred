"""Facts and corrections Yashwanth gives Alfred. They outrank everything else.

"No, that's my photo, not my father's", "204554.jpg is me and my father", "my mom's name is
Lakshmi": saved the moment they're said, shown to the model at the start of every session and
after every change, and returned first by memory search, so a mistake isn't repeated.
"""

from __future__ import annotations

import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS fact (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    text TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'fact',      -- fact | correction | preference
    active INTEGER NOT NULL DEFAULT 1
);
"""


class Facts:
    def __init__(self, store):
        self.store = store
        with store._lock, store.conn:
            store.conn.executescript(SCHEMA)

    def add(self, text: str, kind: str = "fact") -> int:
        text = text.strip()
        with self.store._lock, self.store.conn:
            dup = self.store.conn.execute("SELECT id FROM fact WHERE active = 1 AND LOWER(text) = LOWER(?)",
                                          (text,)).fetchone()
            if dup:
                return dup[0]
            return self.store.conn.execute("INSERT INTO fact(ts, text, kind) VALUES (?,?,?)",
                                           (time.time(), text, kind)).lastrowid

    def forget(self, contains: str) -> int:
        with self.store._lock, self.store.conn:
            return self.store.conn.execute("UPDATE fact SET active = 0 WHERE active = 1 AND LOWER(text) LIKE ?",
                                           (f"%{contains.lower()}%",)).rowcount

    def all(self) -> list[dict]:
        with self.store._lock:
            return [{"id": r[0], "ts": r[1], "text": r[2], "kind": r[3]} for r in self.store.conn.execute(
                "SELECT id, ts, text, kind FROM fact WHERE active = 1 ORDER BY ts")]

    semantic = None   # memory.semantic.SemanticIndex, set by the app

    def matching(self, query: str, limit: int = 8) -> list[dict]:
        if self.semantic is not None:
            try:
                ids = []
                for ranking in self.semantic.search(query, kinds=("fact",), limit=limit):
                    ids += [iid for _, iid, sim in ranking if sim > 0.3 and iid not in ids]
                by_id = {f["id"]: f for f in self.all()}
                hits = [by_id[i] for i in ids if i in by_id][:limit]
                if hits:
                    return hits
            except Exception:
                pass
        words = [w for w in query.lower().split() if len(w) > 2]
        facts = self.all()
        scored = [(sum(w in f["text"].lower() for w in words), f) for f in facts]
        return [f for s, f in sorted(scored, key=lambda x: -x[0]) if s > 0][:limit]

    def prompt_block(self, user: str = "Yashwanth", limit: int = 20) -> str:
        """The most recent facts only; older ones are found through memory_search."""
        facts = self.all()[-limit:]
        if not facts:
            return ""
        return "\n\nFACTS (true; override anything else):\n" + "\n".join(f"- {f['text']}" for f in facts)


FACT_TOOLS = [
    ("remember_fact", "Save a fact or correction now, as a standalone sentence.",
     {"fact": ("STRING", "the fact"), "kind": ("STRING", "fact, correction or preference")}, ["fact"]),
    ("forget_fact", "Remove a saved fact.", {"contains": ("STRING", "words from it")}, ["contains"]),
]
FACT_TOOL_NAMES = {n for n, *_ in FACT_TOOLS}
FACT_PROMPT = """

CORRECTIONS: when {user} corrects you ("no, that's wrong", "that's not my father"), first call \
remember_fact with the corrected fact, then act on it straight away and don't repeat the mistake. \
Never claim you've noted something unless you called remember_fact. If you are unsure which file \
or photo {user} means, show the closest few candidates and ask, rather than asserting."""
