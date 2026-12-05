"""The event log: episodic memory in SQLite.

Raw evidence (audio clips, keyframes) lives in files under data_dir; rows here point at
them. Every row has a timestamp (UTC epoch seconds) and an episode, so time filters and
temporal joins are cheap. FTS5 gives BM25 keyword search over transcripts and captions.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

EPISODE_GAP_S = 5 * 60  # a new episode starts after 5 minutes with no events

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS episode (
    id INTEGER PRIMARY KEY,
    start_ts REAL NOT NULL,
    end_ts REAL NOT NULL,
    title TEXT,
    summary TEXT,
    importance REAL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS utterance (
    id INTEGER PRIMARY KEY,
    episode_id INTEGER REFERENCES episode(id),
    ts_start REAL NOT NULL,
    ts_end REAL NOT NULL,
    speaker TEXT NOT NULL,          -- me | alfred | other
    text TEXT NOT NULL,
    lang TEXT,
    audio_ref TEXT,
    words_json TEXT
);
CREATE INDEX IF NOT EXISTS utterance_ts ON utterance(ts_start);

CREATE TABLE IF NOT EXISTS frame (
    id INTEGER PRIMARY KEY,
    episode_id INTEGER REFERENCES episode(id),
    ts REAL NOT NULL,
    image_ref TEXT NOT NULL,
    caption TEXT,
    person_present INTEGER
);
CREATE INDEX IF NOT EXISTS frame_ts ON frame(ts);

CREATE TABLE IF NOT EXISTS observation (
    id INTEGER PRIMARY KEY,
    frame_id INTEGER REFERENCES frame(id) ON DELETE CASCADE,
    ts REAL NOT NULL,
    subject TEXT NOT NULL DEFAULT 'me',
    slot TEXT NOT NULL,             -- clothing.top, holding, drink, location, ...
    value TEXT NOT NULL,
    confidence REAL DEFAULT 1.0
);
CREATE INDEX IF NOT EXISTS observation_slot_ts ON observation(slot, ts);

CREATE TABLE IF NOT EXISTS embedding (
    kind TEXT NOT NULL,             -- utterance | frame
    item_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    dim INTEGER NOT NULL,
    scale REAL NOT NULL,            -- int8 scalar quantization: vec ~= q * scale
    vec BLOB NOT NULL,
    PRIMARY KEY (kind, item_id)
);

CREATE VIRTUAL TABLE IF NOT EXISTS utterance_fts USING fts5(
    text, content='utterance', content_rowid='id', tokenize='unicode61 remove_diacritics 0'
);
CREATE TRIGGER IF NOT EXISTS utterance_ai AFTER INSERT ON utterance BEGIN
    INSERT INTO utterance_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS utterance_ad AFTER DELETE ON utterance BEGIN
    INSERT INTO utterance_fts(utterance_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;

CREATE VIRTUAL TABLE IF NOT EXISTS frame_fts USING fts5(
    caption, content='frame', content_rowid='id', tokenize='unicode61 remove_diacritics 0'
);
CREATE TRIGGER IF NOT EXISTS frame_ai AFTER INSERT ON frame WHEN new.caption IS NOT NULL BEGIN
    INSERT INTO frame_fts(rowid, caption) VALUES (new.id, new.caption);
END;
CREATE TRIGGER IF NOT EXISTS frame_au AFTER UPDATE OF caption ON frame BEGIN
    INSERT INTO frame_fts(frame_fts, rowid, caption)
        SELECT 'delete', old.id, old.caption WHERE old.caption IS NOT NULL;
    INSERT INTO frame_fts(rowid, caption) SELECT new.id, new.caption WHERE new.caption IS NOT NULL;
END;
CREATE TRIGGER IF NOT EXISTS frame_ad AFTER DELETE ON frame WHEN old.caption IS NOT NULL BEGIN
    INSERT INTO frame_fts(frame_fts, rowid, caption) VALUES ('delete', old.id, old.caption);
END;

-- what Alfred did: showed a photo, played a video, opened a site, edited a file, a session summary
CREATE TABLE IF NOT EXISTS memory_action (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    ref TEXT                         -- file or URL it involved
);
CREATE INDEX IF NOT EXISTS memory_action_ts ON memory_action(ts);

-- every tool call in Live / typed chat, including quiet ones (for debugging, not searched)
CREATE TABLE IF NOT EXISTS tool_log (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    tool TEXT NOT NULL,
    args TEXT,
    result TEXT
);
CREATE INDEX IF NOT EXISTS tool_log_ts ON tool_log(ts);
CREATE VIRTUAL TABLE IF NOT EXISTS action_fts USING fts5(
    text, content='memory_action', content_rowid='id', tokenize='unicode61 remove_diacritics 0'
);
CREATE TRIGGER IF NOT EXISTS action_ai AFTER INSERT ON memory_action BEGIN
    INSERT INTO action_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS action_ad AFTER DELETE ON memory_action BEGIN
    INSERT INTO action_fts(action_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;
"""


@dataclass
class Evidence:
    kind: str           # utterance | frame | observation
    id: int
    ts: float
    text: str
    ref: str | None = None
    score: float = 0.0


class MemoryStore:
    def __init__(self, db_path: str | Path, data_dir: str | Path | None = None):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.data_dir = Path(data_dir) if data_dir else self.db_path.parent
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    # ---- writing -------------------------------------------------------------

    def _episode_for(self, ts: float) -> int:
        row = self.conn.execute(
            "SELECT id, end_ts FROM episode ORDER BY end_ts DESC LIMIT 1").fetchone()
        if row and ts - row["end_ts"] <= EPISODE_GAP_S and ts >= row["end_ts"] - EPISODE_GAP_S:
            self.conn.execute("UPDATE episode SET end_ts = MAX(end_ts, ?) WHERE id = ?",
                              (ts, row["id"]))
            return row["id"]
        cur = self.conn.execute("INSERT INTO episode(start_ts, end_ts) VALUES (?, ?)", (ts, ts))
        return cur.lastrowid

    def add_utterance(self, text: str, speaker: str = "me", ts_start: float | None = None,
                      ts_end: float | None = None, lang: str | None = None,
                      audio_ref: str | None = None, words: Any = None) -> int:
        ts_start = ts_start if ts_start is not None else time.time()
        ts_end = ts_end if ts_end is not None else ts_start
        with self._lock, self.conn:
            ep = self._episode_for(ts_start)
            cur = self.conn.execute(
                "INSERT INTO utterance(episode_id, ts_start, ts_end, speaker, text, lang,"
                " audio_ref, words_json) VALUES (?,?,?,?,?,?,?,?)",
                (ep, ts_start, ts_end, speaker, text, lang, audio_ref,
                 json.dumps(words) if words is not None else None))
            return cur.lastrowid

    def add_frame(self, image_ref: str, ts: float | None = None, caption: str | None = None,
                  person_present: bool | None = None) -> int:
        ts = ts if ts is not None else time.time()
        with self._lock, self.conn:
            ep = self._episode_for(ts)
            cur = self.conn.execute(
                "INSERT INTO frame(episode_id, ts, image_ref, caption, person_present)"
                " VALUES (?,?,?,?,?)",
                (ep, ts, image_ref, caption,
                 None if person_present is None else int(person_present)))
            return cur.lastrowid

    def set_caption(self, frame_id: int, caption: str, person_present: bool | None,
                    observations: dict[str, str] | None = None, confidence: float = 0.8) -> None:
        with self._lock, self.conn:
            row = self.conn.execute("SELECT ts FROM frame WHERE id = ?", (frame_id,)).fetchone()
            if row is None:
                return
            self.conn.execute("UPDATE frame SET caption = ?, person_present = ? WHERE id = ?",
                              (caption, None if person_present is None else int(person_present),
                               frame_id))
            self.conn.execute("DELETE FROM observation WHERE frame_id = ?", (frame_id,))
            for slot, value in (observations or {}).items():
                if value and str(value).strip().lower() not in ("none", "null", "unknown", "n/a"):
                    self.conn.execute(
                        "INSERT INTO observation(frame_id, ts, slot, value, confidence)"
                        " VALUES (?,?,?,?,?)", (frame_id, row["ts"], slot, str(value), confidence))

    def add_observation(self, slot: str, value: str, ts: float | None = None,
                        frame_id: int | None = None, confidence: float = 1.0,
                        subject: str = "me") -> int:
        with self._lock, self.conn:
            cur = self.conn.execute(
                "INSERT INTO observation(frame_id, ts, subject, slot, value, confidence)"
                " VALUES (?,?,?,?,?,?)",
                (frame_id, ts if ts is not None else time.time(), subject, slot, value, confidence))
            return cur.lastrowid

    def log_tool(self, tool: str, args: str, result: str) -> None:
        with self._lock, self.conn:
            self.conn.execute("INSERT INTO tool_log(ts, tool, args, result) VALUES (?,?,?,?)",
                              (time.time(), tool, args[:1000], result[:1000]))

    def add_action(self, kind: str, text: str, ref: str | None = None, ts: float | None = None) -> int:
        with self._lock, self.conn:
            return self.conn.execute("INSERT INTO memory_action(ts, kind, text, ref) VALUES (?,?,?,?)",
                                     (ts or time.time(), kind, text[:1000], ref)).lastrowid

    def put_embedding(self, kind: str, item_id: int, ts: float, vec) -> None:
        import numpy as np
        v = np.asarray(vec, dtype=np.float32)
        scale = float(np.abs(v).max() / 127.0) or 1.0
        q = np.clip(np.round(v / scale), -127, 127).astype(np.int8)
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO embedding(kind, item_id, ts, dim, scale, vec)"
                " VALUES (?,?,?,?,?,?)", (kind, item_id, ts, len(v), scale, q.tobytes()))

    # ---- reading -------------------------------------------------------------

    def uncaptioned_frames(self, limit: int = 50) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM frame WHERE caption IS NULL ORDER BY ts LIMIT ?", (limit,)).fetchall()

    def recent_utterances(self, n: int = 10) -> list[sqlite3.Row]:
        rows = self.conn.execute(
            "SELECT * FROM utterance ORDER BY ts_start DESC LIMIT ?", (n,)).fetchall()
        return list(reversed(rows))

    def search_text(self, query: str, t0: float | None = None, t1: float | None = None,
                    limit: int = 50) -> list[Evidence]:
        """BM25 over utterances and frame captions, filtered by time."""
        fts = to_fts_query(query)
        if not fts:
            return []
        t0 = t0 if t0 is not None else 0.0
        t1 = t1 if t1 is not None else 1e12
        out: list[Evidence] = []
        rows = self.conn.execute(
            "SELECT u.id, u.ts_start AS ts, u.speaker, u.text, u.audio_ref, bm25(utterance_fts) AS s"
            " FROM utterance_fts JOIN utterance u ON u.id = utterance_fts.rowid"
            " WHERE utterance_fts MATCH ? AND u.ts_start BETWEEN ? AND ?"
            " ORDER BY s LIMIT ?", (fts, t0, t1, limit)).fetchall()
        out += [Evidence("utterance", r["id"], r["ts"], f'{r["speaker"]}: {r["text"]}',
                         r["audio_ref"], -r["s"]) for r in rows]
        rows = self.conn.execute(
            "SELECT f.id, f.ts, f.caption, f.image_ref, bm25(frame_fts) AS s"
            " FROM frame_fts JOIN frame f ON f.id = frame_fts.rowid"
            " WHERE frame_fts MATCH ? AND f.ts BETWEEN ? AND ?"
            " ORDER BY s LIMIT ?", (fts, t0, t1, limit)).fetchall()
        out += [Evidence("frame", r["id"], r["ts"], f'seen: {r["caption"]}', r["image_ref"],
                         -r["s"]) for r in rows]
        rows = self.conn.execute(
            "SELECT a.id, a.ts, a.text, a.ref, bm25(action_fts) AS s"
            " FROM action_fts JOIN memory_action a ON a.id = action_fts.rowid"
            " WHERE action_fts MATCH ? AND a.ts BETWEEN ? AND ?"
            " ORDER BY s LIMIT ?", (fts, t0, t1, limit)).fetchall()
        out += [Evidence("action", r["id"], r["ts"], f'alfred did: {r["text"]}', r["ref"], -r["s"])
                for r in rows]
        out.sort(key=lambda e: -e.score)
        return out[:limit]

    def search_slots(self, slots: Iterable[str], t0: float | None = None,
                     t1: float | None = None, limit: int = 50) -> list[Evidence]:
        """Attribute lookup: group observations by value, weighted by confidence."""
        slots = list(slots)
        if not slots:
            return []
        where = " OR ".join("o.slot = ? OR o.slot LIKE ?" for _ in slots)
        params: list[Any] = []
        for s in slots:
            params += [s, f"{s}.%"]
        rows = self.conn.execute(
            f"SELECT o.slot, o.value, SUM(o.confidence) AS w, COUNT(*) AS n, MIN(o.ts) AS first,"
            f" MAX(o.ts) AS last, MIN(o.id) AS id, MAX(f.image_ref) AS ref"
            f" FROM observation o LEFT JOIN frame f ON f.id = o.frame_id"
            f" WHERE ({where}) AND o.ts BETWEEN ? AND ?"
            f" GROUP BY o.slot, o.value ORDER BY w DESC LIMIT ?",
            (*params, t0 or 0.0, t1 or 1e12, limit)).fetchall()
        return [Evidence("observation", r["id"], r["first"],
                         f'{r["slot"]} = {r["value"]} (seen in {r["n"]} frames,'
                         f' {_hhmm(r["first"])}-{_hhmm(r["last"])})', r["ref"], r["w"])
                for r in rows]

    def window(self, ts: float, seconds: float = 120) -> list[Evidence]:
        """Everything within +-seconds of ts: the temporal join behind 'while we were talking'."""
        a, b = ts - seconds, ts + seconds
        out = [Evidence("frame", r["id"], r["ts"], f'seen: {r["caption"]}', r["image_ref"])
               for r in self.conn.execute(
                   "SELECT * FROM frame WHERE ts BETWEEN ? AND ? AND caption IS NOT NULL", (a, b))]
        out += [Evidence("observation", r["id"], r["ts"], f'{r["slot"]} = {r["value"]}')
                for r in self.conn.execute(
                    "SELECT * FROM observation WHERE ts BETWEEN ? AND ?", (a, b))]
        return out

    def all_embeddings(self, t0: float | None = None, t1: float | None = None):
        import numpy as np
        rows = self.conn.execute(
            "SELECT kind, item_id, ts, dim, scale, vec FROM embedding WHERE ts BETWEEN ? AND ?",
            (t0 or 0.0, t1 or 1e12)).fetchall()
        if not rows:
            return [], np.zeros((0, 0), dtype=np.float32)
        mat = np.stack([np.frombuffer(r["vec"], dtype=np.int8).astype(np.float32) * r["scale"]
                        for r in rows])
        return [(r["kind"], r["item_id"], r["ts"]) for r in rows], mat

    def get_item(self, kind: str, item_id: int) -> Evidence | None:
        if kind == "utterance":
            r = self.conn.execute("SELECT * FROM utterance WHERE id = ?", (item_id,)).fetchone()
            return r and Evidence("utterance", r["id"], r["ts_start"],
                                  f'{r["speaker"]}: {r["text"]}', r["audio_ref"])
        if kind == "action":
            r = self.conn.execute("SELECT * FROM memory_action WHERE id = ?", (item_id,)).fetchone()
            return r and Evidence("action", r["id"], r["ts"], f'alfred did: {r["text"]}', r["ref"])
        if kind == "fact":
            r = self.conn.execute("SELECT * FROM fact WHERE id = ? AND active = 1", (item_id,)).fetchone()
            return r and Evidence("fact", r["id"], r["ts"], f'FACT: {r["text"]}')
        r = self.conn.execute("SELECT * FROM frame WHERE id = ?", (item_id,)).fetchone()
        return r and Evidence("frame", r["id"], r["ts"], f'seen: {r["caption"]}', r["image_ref"])

    # ---- privacy -------------------------------------------------------------

    def forget_since(self, since_ts: float) -> dict[str, int]:
        """Hard-delete everything recorded at or after since_ts, including media files."""
        with self._lock, self.conn:
            files = [r[0] for r in self.conn.execute(
                "SELECT audio_ref FROM utterance WHERE ts_start >= ? AND audio_ref IS NOT NULL"
                " UNION ALL SELECT image_ref FROM frame WHERE ts >= ?", (since_ts, since_ts))]
            counts = {
                "observations": self.conn.execute(
                    "DELETE FROM observation WHERE ts >= ?", (since_ts,)).rowcount,
                "utterances": self.conn.execute(
                    "DELETE FROM utterance WHERE ts_start >= ?", (since_ts,)).rowcount,
                "frames": self.conn.execute(
                    "DELETE FROM frame WHERE ts >= ?", (since_ts,)).rowcount,
            }
            self.conn.execute("DELETE FROM embedding WHERE ts >= ?", (since_ts,))
            self.conn.execute("DELETE FROM episode WHERE start_ts >= ?", (since_ts,))
        removed = 0
        for f in files:
            p = Path(f) if Path(f).is_absolute() else self.data_dir / f
            try:
                p.unlink()
                removed += 1
            except FileNotFoundError:
                pass
        counts["files"] = removed
        return counts

    def stats(self) -> dict[str, int]:
        q = lambda t: self.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]  # noqa: E731
        return {t: q(t) for t in ("episode", "utterance", "frame", "observation", "embedding")}


_STOP = {
    "a", "an", "the", "i", "me", "my", "was", "were", "is", "am", "are", "what", "when",
    "where", "who", "did", "do", "does", "you", "we", "us", "our", "of", "to", "in", "on",
    "at", "for", "with", "about", "and", "or", "it", "that", "this", "ago", "days", "day",
    "hours", "yesterday", "today", "last", "week", "how", "which", "alfred", "tell", "remember",
    "morning", "evening", "afternoon", "night", "while", "be", "have", "had", "has", "can",
    "could", "would", "should", "please", "said", "say",
}


def to_fts_query(text: str) -> str:
    import re
    tokens = re.findall(r"[\wಀ-೿]+", text.lower())
    keep = [t for t in tokens if t not in _STOP and not t.isdigit() and len(t) > 1]
    return " OR ".join(f'"{t}"' for t in dict.fromkeys(keep))


def _hhmm(ts: float) -> str:
    return time.strftime("%H:%M", time.localtime(ts))
