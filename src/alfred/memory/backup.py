"""Safety copies of Alfred's memory database.

memory.db is production data and, for now, lives only on this laptop. SQLite's online backup
API copies it consistently even while the app is writing (WAL mode). Snapshots go to
`data/backups/` (same disk: this protects against corruption and bad changes, not against
losing the disk; copy that folder elsewhere for that). Media files (frames, photos) are not
copied here; they're large and write-once.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path


def snapshot(db_path: Path, backups_dir: Path, tag: str = "") -> Path:
    """Consistent copy of the live database. Returns the snapshot path."""
    backups_dir.mkdir(parents=True, exist_ok=True)
    name = time.strftime("memory-%Y%m%d-%H%M%S") + (f"-{tag}" if tag else "") + ".db"
    out = backups_dir / name
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(out))
    try:
        src.backup(dst)
        ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
        if ok != "ok":
            raise RuntimeError(f"snapshot failed its integrity check: {ok}")
    finally:
        dst.close()
        src.close()
    return out


def daily_snapshot(db_path: Path, backups_dir: Path, keep: int = 7, max_total_gb: float = 5.0,
                   max_free_fraction: float = 0.10) -> Path | None:
    """At most one automatic snapshot a day; keeps the newest `keep` automatic ones, but never
    more than `max_total_gb` in total or `max_free_fraction` of the free disk space (always at
    least the newest one). Snapshots taken by hand or before a migration (tagged) are never pruned."""
    import shutil
    if not db_path.exists():
        return None
    backups_dir.mkdir(parents=True, exist_ok=True)
    today = time.strftime("memory-%Y%m%d-")
    autos = sorted(p for p in backups_dir.glob("memory-*.db") if p.stem.count("-") == 2)
    if any(p.name.startswith(today) for p in autos):
        return None
    out = snapshot(db_path, backups_dir)
    autos = sorted(p for p in backups_dir.glob("memory-*.db") if p.stem.count("-") == 2)
    for old in autos[:-keep]:
        old.unlink(missing_ok=True)
    # size caps: drop the oldest automatic snapshots until within budget
    budget = min(max_total_gb * 1e9, shutil.disk_usage(backups_dir).free * max_free_fraction)
    autos = sorted(p for p in backups_dir.glob("memory-*.db") if p.stem.count("-") == 2)
    while len(autos) > 1 and sum(p.stat().st_size for p in autos) > budget:
        autos.pop(0).unlink(missing_ok=True)
    return out


def list_snapshots(backups_dir: Path) -> list[tuple[Path, float]]:
    return [(p, p.stat().st_size / 1e6) for p in sorted(backups_dir.glob("memory-*.db"), reverse=True)]
