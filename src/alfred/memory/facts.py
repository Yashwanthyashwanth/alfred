"""Facts and corrections Yashwanth gives Alfred. They outrank everything else.

"No, that's my photo, not my father's", "204554.jpg is me and my father", "my mom's name is
Lakshmi": saved the moment they're said; the ones relevant to what is being said are given to the
model each turn, and memory search returns them first, so a mistake isn't repeated. Standing
instructions (kind "instruction") are always in the prompt, within a token budget.
"""

from __future__ import annotations

import re
import time

STOP = {"the", "and", "you", "your", "are", "was", "what", "this", "that", "with", "have", "for",
        "can", "did", "does", "not", "but", "okay", "yeah", "like", "know", "just", "right", "sir"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS fact (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    text TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'fact',      -- fact | correction | preference | instruction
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
        words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2 and w not in STOP]
        facts = self.all()
        scored = [(sum(re.search(rf"\b{re.escape(w)}", f["text"].lower()) is not None for w in words), f) for f in facts]
        return [f for s, f in sorted(scored, key=lambda x: -x[0]) if s > 0][:limit]

    budget_tokens = 1500   # standing instructions always ride in the prompt; past this they crowd it

    def instructions(self) -> list[dict]:
        return [f for f in self.all() if f["kind"] == "instruction"]

    def instruction_usage(self) -> tuple[int, int]:
        """(tokens the standing instructions take, budget). ~4 characters per token."""
        return sum(len(f["text"]) + 3 for f in self.instructions()) // 4, self.budget_tokens

    def add_instruction(self, text: str, user: str = "Yashwanth") -> str:
        """Save a standing instruction, flag similar ones that may conflict, warn near the budget."""
        used, budget = self.instruction_usage()
        if used + len(text) // 4 > budget:
            return (f"Not saved: standing instructions are full ({used}/{budget} tokens). Tell {user} and ask "
                    "which ones to remove or merge first.")
        similar = [f for f in self.matching(text, 5) if f["kind"] == "instruction"
                   and f["text"].strip().lower() != text.strip().lower()][:3]
        self.add(text, "instruction")
        used, budget = self.instruction_usage()
        out = f"Saved instruction (standing instructions: {used}/{budget} tokens)."
        if similar:
            out += (" Related ones already saved: " + " | ".join(f["text"] for f in similar) + f". If the new one "
                    f"contradicts any of these, ask {user} which to keep and forget_fact the other.")
        if used >= 0.75 * budget:
            out += f" Tell {user} the instruction list is {100 * used // budget}% full and should be reviewed soon."
        return out

    def prompt_block(self, user: str = "Yashwanth") -> str:
        """All standing instructions. Facts aren't listed: the relevant ones are retrieved each turn."""
        rules = self.instructions()
        out = ""
        if rules:
            out += f"\n\nSTANDING INSTRUCTIONS from {user} (always follow):\n" + "\n".join(f"- {f['text']}" for f in rules)
            used, budget = self.instruction_usage()
            if used >= 0.75 * budget:
                out += (f"\n(These are {100 * used // budget}% of their budget: early in the conversation, tell {user} "
                        "they should be reviewed, and ask about any that conflict.)")
        return out


FACT_TOOLS = [
    ("remember_fact", "Save a fact or correction now, as a standalone sentence.",
     {"fact": ("STRING", "the fact"), "kind": ("STRING", "fact, correction, preference or instruction")}, ["fact"]),
    ("forget_fact", "Remove a saved fact.", {"contains": ("STRING", "words from it")}, ["contains"]),
]
FACT_TOOL_NAMES = {n for n, *_ in FACT_TOOLS}
FACT_PROMPT = """

MEMORY: whenever {user} tells you something worth keeping (a fact, a correction, or how you should \
behave from now on), call remember_fact straight away (kind instruction for how to behave), then act \
on it. Saved facts relevant to the conversation arrive as notes; memory_search finds the rest. Never claim \
you've noted or saved something unless you called remember_fact this turn. If you are unsure which file \
or photo {user} means, show the closest few candidates and ask, rather than asserting."""
