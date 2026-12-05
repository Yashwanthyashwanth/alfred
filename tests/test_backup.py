import sqlite3

from alfred.memory import MemoryStore
from alfred.memory.backup import daily_snapshot, snapshot


def test_snapshot_is_consistent_copy(tmp_path):
    store = MemoryStore(tmp_path / "memory.db", tmp_path)
    store.add_utterance("hello", "me")
    out = snapshot(tmp_path / "memory.db", tmp_path / "backups", tag="manual")
    c = sqlite3.connect(out)
    assert c.execute("SELECT text FROM utterance").fetchone()[0] == "hello"
    assert out.name.endswith("-manual.db")


def test_daily_snapshot_once_a_day_and_pruned(tmp_path):
    MemoryStore(tmp_path / "memory.db", tmp_path).add_utterance("x", "me")
    b = tmp_path / "backups"
    b.mkdir()
    for d in range(1, 10):                               # 9 old automatic snapshots
        (b / f"memory-202611{d:02d}-010000.db").write_bytes(b"old")
    (b / "memory-20261101-010000-before-migration.db").write_bytes(b"keep")
    assert daily_snapshot(tmp_path / "memory.db", b, keep=7) is not None
    assert daily_snapshot(tmp_path / "memory.db", b, keep=7) is None   # already today
    autos = [p for p in b.glob("memory-*.db") if p.stem.count("-") == 2]
    assert len(autos) == 7
    assert (b / "memory-20261101-010000-before-migration.db").exists()  # tagged ones kept


def test_size_cap_keeps_at_least_newest(tmp_path):
    MemoryStore(tmp_path / "memory.db", tmp_path).add_utterance("x", "me")
    b = tmp_path / "backups"
    b.mkdir()
    for d in range(1, 6):
        (b / f"memory-202611{d:02d}-010000.db").write_bytes(b"0" * 1000)
    daily_snapshot(tmp_path / "memory.db", b, keep=7, max_total_gb=1e-9)   # tiny budget
    autos = [p for p in b.glob("memory-*.db") if p.stem.count("-") == 2]
    assert len(autos) == 1                                  # only today's survives
