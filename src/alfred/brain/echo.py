"""Offline brain for tests and wiring checks: repeats the question and shows memory hits."""

from __future__ import annotations

from typing import Iterator

from .base import Message


class EchoBrain:
    name = "echo"
    is_local = True
    streams = True

    def available(self) -> tuple[bool, str]:
        return True, "ok"

    def stream(self, messages: list[Message]) -> Iterator[str]:
        user = next((m.content for m in reversed(messages) if m.role == "user"), "")
        memory = [m.content for m in messages if m.role == "system" and "MEMORY" in m.content]
        reply = f"You said: {user}."
        if memory:
            lines = [l for l in memory[-1].splitlines() if l.startswith("- ")]
            reply += f" I found {len(lines)} memory items."
        for word in reply.split(" "):
            yield word + " "
