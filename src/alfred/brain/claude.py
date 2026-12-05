"""Claude via the Anthropic API. Off unless brain.claude.enabled = true."""

from __future__ import annotations

import os
from typing import Iterator

from .base import BrainError, Message


class ClaudeBrain:
    name = "claude"
    is_local = False
    streams = True

    def __init__(self, model: str, api_key_env: str = "ANTHROPIC_API_KEY", enabled: bool = False):
        self.model = model
        self.api_key_env = api_key_env
        self.enabled = enabled

    def available(self) -> tuple[bool, str]:
        if not self.enabled:
            return False, "disabled (set brain.claude.enabled = true)"
        if not os.environ.get(self.api_key_env):
            return False, f"set {self.api_key_env} in .env"
        try:
            import anthropic  # noqa: F401
        except ImportError:
            return False, "pip install -e .[claude]"
        return True, "ok"

    def stream(self, messages: list[Message]) -> Iterator[str]:
        ok, why = self.available()
        if not ok:
            raise BrainError(f"claude: {why}")
        import anthropic

        system = "\n\n".join(m.content for m in messages if m.role == "system")
        convo = [{"role": m.role, "content": m.content} for m in messages if m.role != "system"]
        try:
            client = anthropic.Anthropic(api_key=os.environ[self.api_key_env])
            with client.messages.stream(model=self.model, max_tokens=1024,
                                        system=system, messages=convo) as s:
                yield from s.text_stream
        except Exception as e:
            raise BrainError(f"claude: {e}") from e
