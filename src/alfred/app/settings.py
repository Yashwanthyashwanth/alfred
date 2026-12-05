"""Read and write config.toml from the app, keeping its comments."""

from __future__ import annotations

from pathlib import Path

import tomlkit

from ..config import Config, load_config


def save_settings(root: Path, changes: dict[str, object]) -> Config:
    """Apply {"brain.default": "gemini", ...} to config.toml and return the reloaded config."""
    path = root / "config.toml"
    if not path.exists():
        example = root / "config.example.toml"
        path.write_text(example.read_text(encoding="utf-8") if example.exists() else "",
                        encoding="utf-8")
    doc = tomlkit.parse(path.read_text(encoding="utf-8"))
    for dotted, value in changes.items():
        *parents, key = dotted.split(".")
        node = doc
        for p in parents:
            if p not in node:
                node[p] = tomlkit.table()
            node = node[p]
        node[key] = value
    path.write_text(tomlkit.dumps(doc), encoding="utf-8")
    return load_config(root=root)
