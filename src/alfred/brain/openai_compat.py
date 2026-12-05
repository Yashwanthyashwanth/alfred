"""One adapter for every OpenAI-compatible endpoint: OpenAI, Ollama, Groq, Cerebras."""

from __future__ import annotations

import os
from typing import Iterator

from .base import BrainError, Message


class OpenAICompatBrain:
    streams = True

    def __init__(self, name: str, model: str, base_url: str,
                 api_key_env: str | None = None, is_local: bool = False):
        self.name = name
        self.model = model
        self.base_url = base_url
        self.api_key_env = api_key_env
        self.is_local = is_local
        self._client = None
        self.last_usage: tuple[int, int] | None = None   # (prompt_tokens, completion_tokens)

    def _key(self) -> str | None:
        if self.api_key_env:
            return os.environ.get(self.api_key_env) or None
        return "ollama"  # local servers ignore the key, the SDK needs one

    def available(self) -> tuple[bool, str]:
        if self.api_key_env and not self._key():
            return False, f"set {self.api_key_env} in .env"
        if self.is_local:
            import httpx
            try:
                root = self.base_url.rsplit("/v1", 1)[0]
                httpx.get(root, timeout=1.5)
            except Exception:
                return False, f"no server at {self.base_url} (is Ollama running?)"
        return True, "ok"

    def _get_client(self):
        if self._client is None:
            try:
                from openai import OpenAI
            except ImportError as e:  # pragma: no cover
                raise BrainError("pip install openai") from e
            self._client = OpenAI(api_key=self._key(), base_url=self.base_url, timeout=60)
        return self._client

    def stream(self, messages: list[Message]) -> Iterator[str]:
        ok, why = self.available() if self.api_key_env else (True, "")
        if not ok:
            raise BrainError(f"{self.name}: {why}")
        self.last_usage = None
        try:
            resp = self._get_client().chat.completions.create(
                model=self.model,
                messages=[{"role": m.role, "content": m.content} for m in messages],
                stream=True,
                stream_options={"include_usage": True},
            )
            for chunk in resp:
                if getattr(chunk, "usage", None):
                    u = chunk.usage
                    self.last_usage = (int(u.prompt_tokens or 0), int(u.completion_tokens or 0))
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta.content
                if delta:
                    yield delta
        except BrainError:
            raise
        except Exception as e:
            raise BrainError(f"{self.name}: {e}") from e
