"""CI check: every key in config.example.toml is documented in docs/configuration.md."""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def keys(d: dict, prefix: str = "") -> list[str]:
    out = []
    for k, v in d.items():
        full = f"{prefix}{k}"
        out += keys(v, full + ".") if isinstance(v, dict) else [full]
    return out


def main() -> int:
    cfg = tomllib.loads((ROOT / "config.example.toml").read_text(encoding="utf-8"))
    doc = (ROOT / "docs" / "configuration.md").read_text(encoding="utf-8")
    missing = []
    for k in keys(cfg):
        section, _, name = k.rpartition(".")
        # documented either as the full key or as part of a "section.a / b / c" row
        if f"`{k}`" in doc:
            continue
        rows = [line for line in doc.splitlines() if f"`{section}." in line and (f"`{name}`" in line or f".{name}`" in line or f"/ {name}" in line or f"/ `{name}`" in line)]
        if not rows:
            missing.append(k)
    if missing:
        print("Config keys missing from docs/configuration.md:\n  " + "\n  ".join(missing))
        return 1
    print(f"config docs ok: {len(keys(cfg))} keys documented")
    return 0


if __name__ == "__main__":
    sys.exit(main())
