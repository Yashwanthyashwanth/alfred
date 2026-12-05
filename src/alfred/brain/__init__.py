"""Brain registry and runtime switch."""

from __future__ import annotations

import re
import time
from typing import Iterator

from ..config import Config
from .base import Brain, BrainError, Message
from .claude import ClaudeBrain
from .codex import CodexBrain
from .echo import EchoBrain
from .openai_compat import OpenAICompatBrain

__all__ = ["Brain", "BrainError", "BrainManager", "Message", "build_brains"]

KANNADA_RE = re.compile(r"[ಀ-೿]")


def is_kannada(text: str) -> bool:
    return bool(KANNADA_RE.search(text or ""))


def build_brains(cfg: Config) -> dict[str, Brain]:
    b = cfg.section("brain")
    oa, ol, gq = b.get("openai", {}), b.get("ollama", {}), b.get("groq", {})
    cl, cx, gm = b.get("claude", {}), b.get("chatgpt-plan", {}), b.get("gemini", {})
    return {
        "openai": OpenAICompatBrain("openai", oa.get("model", "gpt-6-luna"),
                                    oa.get("base_url", "https://api.openai.com/v1"),
                                    oa.get("api_key_env", "OPENAI_API_KEY")),
        "ollama": OpenAICompatBrain("ollama", ol.get("model", "qwen3:4b"),
                                    ol.get("base_url", "http://localhost:11434/v1"),
                                    None, is_local=True),
        "groq": OpenAICompatBrain("groq", gq.get("model", "llama-3.3-70b-versatile"),
                                  gq.get("base_url", "https://api.groq.com/openai/v1"),
                                  gq.get("api_key_env", "GROQ_API_KEY")),
        "claude": ClaudeBrain(cl.get("model", "claude-haiku-5-5"),
                              cl.get("api_key_env", "ANTHROPIC_API_KEY"),
                              bool(cl.get("enabled", False))),
        "gemini": OpenAICompatBrain("gemini", gm.get("model", "gemini-3.5-flash-lite"),
                                    gm.get("base_url",
                                           "https://generativelanguage.googleapis.com/v1beta/openai/"),
                                    gm.get("api_key_env", "GEMINI_API_KEY")),
        "chatgpt-plan": CodexBrain(cx.get("command", "codex")),
        "echo": EchoBrain(),
    }


# "use the local brain", "switch to openai", "brain claude", Kannada: "ಲೋಕಲ್ ಬ್ರೇನ್ ಬಳಸು"
_ALIASES = {
    "local": "ollama", "offline": "ollama", "ollama": "ollama", "ಲೋಕಲ್": "ollama",
    "openai": "openai", "open ai": "openai", "chatgpt": "openai", "gpt": "openai", "cloud": "openai",
    "claude": "claude", "anthropic": "claude",
    "gemini": "gemini", "google": "gemini",
    "groq": "groq", "codex": "chatgpt-plan", "chatgpt plan": "chatgpt-plan", "plan": "chatgpt-plan",
    "echo": "echo", "test": "echo",
}
_SWITCH_RE = re.compile(
    r"^(?:please\s+)?(?:use|switch to|change to|switch the brain to|brain)\s+(?:the\s+)?"
    r"(?P<target>[a-z ]+?)(?:\s+(?:brain|model))?(?:\s+please)?\s*[.!?]*$"
)


def parse_switch_command(text: str) -> str | None:
    """Return a brain name if the utterance asks to switch brains, else None."""
    t = re.sub(r"[,\s]+", " ", text.strip().lower())
    t = re.sub(r"^(?:hey |ok )?(?:alfred|ಆಲ್ಫ್ರೆಡ್)[ .!]*", "", t).strip()
    if "ಬ್ರೇನ್" in t:  # Kannada phrasing, e.g. "ಲೋಕಲ್ ಬ್ರೇನ್ ಬಳಸು"
        for word, target in sorted(_ALIASES.items(), key=lambda kv: -len(kv[0])):
            if word in t:
                return target
        return None
    m = _SWITCH_RE.match(t)
    if not m:
        return None
    return _ALIASES.get(m.group("target").strip())


class BrainManager:
    def __init__(self, cfg: Config, brains: dict[str, Brain] | None = None):
        self.cfg = cfg
        self.brains = brains or build_brains(cfg)
        self.active = cfg.get("brain.default", "ollama")
        self.fallback = list(cfg.get("brain.fallback", []))
        self.kannada_policy = cfg.get("brain.kannada_policy", "english")
        self.last_used: str | None = None

    def status(self) -> list[tuple[str, bool, str]]:
        return [(n, *b.available()) for n, b in self.brains.items()]

    def switch(self, name: str) -> tuple[bool, str]:
        if name not in self.brains:
            return False, f"unknown brain '{name}'. Options: {', '.join(self.brains)}"
        ok, why = self.brains[name].available()
        if not ok:
            return False, f"{name} is not available: {why}"
        self.active = name
        return True, f"Now using the {name} brain."

    def _order(self, user_text: str) -> list[str]:
        order = [self.active] + [f for f in self.fallback if f != self.active]
        if (is_kannada(user_text) and self.kannada_policy == "cloud"
                and self.brains[self.active].is_local and self.active != "echo"):
            clouds = [n for n in ("openai", "claude", "groq")
                      if n in self.brains and self.brains[n].available()[0]]
            order = clouds[:1] + order
        return order

    on_usage = None  # callable(brain_name, model, (prompt, completion) | None, latency_ms,
    #                  duration_ms, user_text, reply, status)

    def _report(self, name, brain, t0, first, user_text, parts, status):
        if self.on_usage is None:
            return
        try:
            now = time.perf_counter()
            self.on_usage(name, getattr(brain, "model", name), getattr(brain, "last_usage", None),
                          (first - t0) * 1000 if first else None, (now - t0) * 1000,
                          user_text, "".join(parts), status)
        except Exception:
            pass  # usage logging must never break a reply

    def stream(self, messages: list[Message], user_text: str = "") -> Iterator[str]:
        errors = []
        for name in self._order(user_text):
            brain = self.brains.get(name)
            if brain is None:
                continue
            produced = False
            t0, first, parts = time.perf_counter(), None, []
            try:
                for chunk in brain.stream(messages):
                    produced = True
                    self.last_used = name
                    first = first or time.perf_counter()
                    parts.append(chunk)
                    yield chunk
                self._report(name, brain, t0, first, user_text, parts, "ok")
                return
            except BrainError as e:
                self._report(name, brain, t0, first, user_text, parts, f"error: {e}"[:200])
                if produced:  # failed mid-reply; don't splice another brain's answer on
                    raise
                errors.append(str(e))
        raise BrainError("all brains failed: " + " | ".join(errors))
