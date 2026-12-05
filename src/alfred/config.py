"""Configuration: config.toml (falls back to config.example.toml) plus .env for secrets."""

from __future__ import annotations

import copy
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


@dataclass
class Config:
    raw: dict[str, Any]
    root: Path = field(default_factory=Path.cwd)

    def section(self, *path: str) -> dict[str, Any]:
        node: Any = self.raw
        for p in path:
            node = node.get(p, {}) if isinstance(node, dict) else {}
        return node if isinstance(node, dict) else {}

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.raw
        for p in dotted.split("."):
            if not isinstance(node, dict) or p not in node:
                return default
            node = node[p]
        return node

    def path(self, dotted: str, default: str) -> Path:
        p = Path(self.get(dotted, default))
        return p if p.is_absolute() else self.root / p

    @property
    def data_dir(self) -> Path:
        # ALFRED_DATA_DIR points everything (memory.db, frames, photos index...) at another folder,
        # e.g. a test copy, so experiments never touch the real memory
        env = os.environ.get("ALFRED_DATA_DIR")
        d = Path(env) if env else self.path("general.data_dir", "data")
        d.mkdir(parents=True, exist_ok=True)
        return d


def load_config(path: str | os.PathLike | None = None, root: Path | None = None) -> Config:
    root = Path(root) if root else Path.cwd()
    if load_dotenv is not None:
        load_dotenv(root / ".env")

    example = root / "config.example.toml"
    if not example.exists():
        example = Path(__file__).resolve().parents[2] / "config.example.toml"
    base: dict = {}
    if example.exists():
        base = tomllib.loads(example.read_text(encoding="utf-8"))

    chosen = Path(path) if path else root / "config.toml"
    user: dict = {}
    if chosen.exists():
        user = tomllib.loads(chosen.read_text(encoding="utf-8"))
    return Config(raw=_deep_merge(base, user), root=root)
