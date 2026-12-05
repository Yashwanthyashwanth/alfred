"""The orchestrator: commands, memory retrieval, brain call, logging."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Iterator

from .brain import BrainManager, Message, is_kannada, parse_switch_command
from .config import Config
from .memory import MemoryStore, Retriever, format_evidence

PERSONA = """You are Alfred, {user}'s personal butler, in the spirit of Alfred Pennyworth: \
loyal, calm, precise, dryly witty, never servile. You run on {user}'s own laptop and \
remember what you have seen and heard. Replies are spoken aloud, so keep them short \
(one to three sentences), with no markdown, lists or emoji. Reply in the language {user} \
used: Kannada (in Kannada script) or English; mixed Kannada-English is fine if they mix. \
When MEMORY is provided, answer from it and mention the time; if it does not contain the \
answer, say you have no record rather than guessing. You keep no secrets from {user} except API keys and .env files: if {user} asks you to \
write down a list, a summary, notes or a feature request (for example to paste into another \
tool), just write it clearly. Current local time: {now}."""

_FORGET_RE = re.compile(
    r"forget (?:the )?(?:last|past) (\d+|an?|one|two|five|ten|fifteen|thirty) ?(minutes?|mins?|hours?)",
    re.IGNORECASE)
_WORDNUM = {"a": 1, "an": 1, "one": 1, "two": 2, "five": 5, "ten": 10, "fifteen": 15, "thirty": 30}


@dataclass
class Turn:
    reply: Iterator[str]
    is_command: bool = False


class Alfred:
    def __init__(self, cfg: Config, store: MemoryStore | None = None,
                 brains: BrainManager | None = None, retriever: Retriever | None = None):
        self.cfg = cfg
        self.store = store or MemoryStore(cfg.data_dir / "memory.db", cfg.data_dir)
        self.brains = brains or BrainManager(cfg)
        if retriever is None:
            embedder = None
            if cfg.get("memory.embeddings", False):
                from .memory import Embedder
                embedder = Embedder(cfg.get("memory.embedding_model"))
            retriever = Retriever(self.store, embedder)
        self.retriever = retriever
        self.semantic = None
        self.history: list[Message] = []
        self.paused = False
        from .usage import Tokens, UsageLog
        self.usage = UsageLog(cfg.data_dir / "memory.db", cfg)

        def on_usage(name, model, usage, latency, duration, user_text, reply, status):
            provider = "ollama" if name == "ollama" else name
            t = Tokens(in_text=usage[0], out_text=usage[1]) if usage else None
            self.usage.record(provider, model, "chat", t, latency, duration, status,
                              request=user_text, response=reply)
        self.brains.on_usage = on_usage

    def log(self, text: str, speaker: str = "me", ts_start: float | None = None,
            ts_end: float | None = None, lang: str | None = None,
            audio_ref: str | None = None) -> int | None:
        """Store an utterance (unless paused) and index it for dense search if enabled."""
        if self.paused:
            return None
        ts_start = ts_start if ts_start is not None else time.time()
        uid = self.store.add_utterance(text, speaker, ts_start, ts_end, lang, audio_ref)
        self.retriever.index("utterance", uid, ts_start, text)
        return uid

    # ---- commands handled locally, never sent to a brain -----------------------

    def _command(self, text: str) -> str | None:
        low = text.strip().lower()
        if target := parse_switch_command(text):
            ok, msg = self.brains.switch(target)
            return msg
        if m := _FORGET_RE.search(low):
            n = _WORDNUM.get(m.group(1), None) or int(m.group(1))
            secs = n * (3600 if m.group(2).startswith("h") else 60)
            counts = self.store.forget_since(time.time() - secs)
            self.history.clear()
            return (f"Done. I have erased the last {n} {m.group(2)}: "
                    f"{counts['utterances']} utterances, {counts['frames']} frames.")
        if re.search(r"\b(pause|stop) (recording|listening|memory)\b", low):
            self.paused = True
            return "Recording paused. Say 'resume recording' when you want me to remember again."
        if re.search(r"\bresume (recording|listening|memory)\b", low):
            self.paused = False
            return "Recording resumed."
        if re.search(r"\bwhich brain\b|\bwhat brain\b", low):
            return f"I am using the {self.brains.active} brain."
        return None

    # ---- main entry ---------------------------------------------------------------

    def respond(self, text: str, speaker_ts: float | None = None, lang: str | None = None,
                audio_ref: str | None = None) -> Turn:
        text = text.strip()
        self.log(text, "me", speaker_ts, lang=lang, audio_ref=audio_ref)
        cmd = self._command(text)
        if cmd is not None:
            return Turn(iter([cmd]), is_command=True)
        return Turn(self._answer(text))

    def _answer(self, text: str) -> Iterator[str]:
        user = self.cfg.get("general.user_name", "sir")
        now = time.strftime("%A %d %B %Y, %H:%M")
        evidence = self.retriever.search(text, top_k=int(self.cfg.get("memory.top_k", 8)))
        # don't feed the question back to itself as a memory
        evidence = [e for e in evidence if not (e.kind == "utterance" and e.text == f"me: {text}")]

        msgs = [Message("system", PERSONA.format(user=user, now=now))]
        if mem := format_evidence(evidence):
            msgs.append(Message("system", mem))
        n = int(self.cfg.get("brain.history_turns", 8)) * 2
        msgs += self.history[-n:]
        msgs.append(Message("user", text))

        parts: list[str] = []
        for chunk in self.brains.stream(msgs, user_text=text):
            parts.append(chunk)
            yield chunk
        reply = "".join(parts).strip()
        self.history += [Message("user", text), Message("assistant", reply)]
        if reply:
            self.log(reply, "alfred", lang="kn" if is_kannada(reply) else "en")
