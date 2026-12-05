"""Experimental: use a ChatGPT plan through the Codex CLI (`codex exec`).

No API key needed; it uses the sign-in from `codex login`. Each turn is a full agent
run, so expect several seconds per reply and no token streaming. Good for zero-spend
tests and batch jobs, not for live voice.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Iterator

from .base import BrainError, Message


class CodexBrain:
    name = "chatgpt-plan"
    is_local = False
    streams = False

    def __init__(self, command: str = "codex", timeout_s: int = 120):
        self.command = command
        self.timeout_s = timeout_s

    def available(self) -> tuple[bool, str]:
        if not shutil.which(self.command):
            return False, "Codex CLI not found (npm i -g @openai/codex, then codex login)"
        return True, "ok"

    @staticmethod
    def _flatten(messages: list[Message]) -> str:
        parts = []
        for m in messages:
            tag = {"system": "INSTRUCTIONS", "user": "USER", "assistant": "ALFRED"}[m.role]
            parts.append(f"[{tag}]\n{m.content}")
        parts.append("Reply as ALFRED with the spoken answer only. Do not run commands or edit files.")
        return "\n\n".join(parts)

    def stream(self, messages: list[Message]) -> Iterator[str]:
        ok, why = self.available()
        if not ok:
            raise BrainError(f"chatgpt-plan: {why}")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "last.txt"
            cmd = [shutil.which(self.command) or self.command, "exec",
                   "--skip-git-repo-check", "--sandbox", "read-only",
                   "--output-last-message", str(out), "-"]
            try:
                proc = subprocess.run(cmd, input=self._flatten(messages), text=True,
                                      encoding="utf-8", capture_output=True,
                                      timeout=self.timeout_s, cwd=tmp)
            except subprocess.TimeoutExpired as e:
                raise BrainError("chatgpt-plan: timed out") from e
            if proc.returncode != 0 or not out.exists():
                raise BrainError(f"chatgpt-plan: {proc.stderr.strip()[-400:]}")
            yield out.read_text(encoding="utf-8").strip()
