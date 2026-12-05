"""The provider interface every brain implements."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator, Literal, Protocol

Role = Literal["system", "user", "assistant"]


@dataclass
class Message:
    role: Role
    content: str


class BrainError(RuntimeError):
    """A provider failed (missing key, network, bad response)."""


class Brain(Protocol):
    name: str
    is_local: bool          # True if no data leaves the laptop
    streams: bool           # True if stream() yields tokens as they arrive

    def available(self) -> tuple[bool, str]:
        """Cheap check: (ok, reason). Must not make a paid request."""
        ...

    def stream(self, messages: list[Message]) -> Iterator[str]:
        """Yield the reply as text chunks. Raise BrainError on failure."""
        ...
