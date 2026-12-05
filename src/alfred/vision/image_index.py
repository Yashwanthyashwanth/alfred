"""Search pictures by what's in them: local CLIP embeddings + recognised faces + labels.

Every picture in Alfred's folders (events, camera history, photos) and in shared folders is
embedded once with CLIP ViT-B/32 on the GPU (~10 ms each) and its faces matched against known
people. A search ranks pictures by:

1. labels and facts Yashwanth gave ("204554.jpg shows me and my father") - strongest,
2. named people whose faces are in the picture ("Mom" named in the People card),
3. how well the picture matches the description (CLIP text-image similarity).

If the best match isn't clearly ahead, callers show several candidates and ask.
"""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path

import numpy as np

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".avif", ".webp", ".bmp"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS image_index (
    path TEXT PRIMARY KEY,
    mtime REAL NOT NULL,
    emb BLOB,                    -- CLIP image embedding, float16, L2-normalised
    people TEXT DEFAULT ''       -- comma-separated person ids found in it
);
"""
SKIP_DIRS = {"faces", "thumbs", ".venv", ".git", "node_modules", "__pycache__"}


class ImageIndex:
    def __init__(self, store, data_dir: Path, roots_fn, models, people=None, facts=None):
        self.store = store
        self.data_dir = Path(data_dir)
        self.roots_fn = roots_fn            # () -> list[Path]
        self.models = models                # vision.analysis.Models (CLIP + faces)
        self.people = people                # vision.analysis.People
        self.facts = facts                  # memory.facts.Facts
        with store._lock, store.conn:
            store.conn.executescript(SCHEMA)
        self._lock = threading.Lock()
        self.indexed = 0

    # ---- building -----------------------------------------------------------------------

    def _files(self, only: Path | None = None) -> list[Path]:
        out = []
        for root in ([only] if only else self.roots_fn()):
            root = Path(root)
            if not root.exists():
                continue
            for p in root.rglob("*"):
                if p.suffix.lower() in IMAGE_EXT and not (SKIP_DIRS & set(p.parts)) and p.is_file():
                    out.append(p)
        return out

    def update(self, limit: int = 2000, only: Path | None = None) -> int:
        """Embed new or changed pictures (newest first). Returns how many were added."""
        from .history import load_frame
        with self.store._lock:
            known = dict(self.store.conn.execute("SELECT path, mtime FROM image_index"))
        files = sorted(self._files(only), key=lambda p: p.stat().st_mtime, reverse=True)
        todo = [p for p in files if known.get(str(p)) != p.stat().st_mtime][:limit]
        n = 0
        for p in todo:
            try:
                img = load_frame(p)
            except Exception:
                continue
            emb = self.models.clip_image(img)
            people = []
            if self.people is not None:
                for femb, crop in self.models.faces(img):
                    pid, _, _ = self.people.identify(femb, None, learn=False, create=False)
                    people.append(str(pid) if pid else "?")
            with self.store._lock, self.store.conn:
                self.store.conn.execute(
                    "INSERT OR REPLACE INTO image_index(path, mtime, emb, people) VALUES (?,?,?,?)",
                    (str(p), p.stat().st_mtime, emb.astype(np.float16).tobytes(), ",".join(people)))
            n += 1
        self.indexed += n
        return n

    # ---- searching ----------------------------------------------------------------------

    def _labels(self) -> dict[str, str]:
        """path -> label text, from label_photo notes, frame captions and facts naming files."""
        labels: dict[str, str] = {}
        with self.store._lock:
            rows = self.store.conn.execute(
                "SELECT f.image_ref, COALESCE(f.caption,'') || ' ' || COALESCE(group_concat(o.value, ' '), '') "
                "FROM frame f LEFT JOIN observation o ON o.frame_id = f.id GROUP BY f.id").fetchall()
        for ref, text in rows:
            labels[str((self.data_dir / ref).resolve())] = text
        with self.store._lock:
            notes = self.store.conn.execute("SELECT value FROM observation WHERE slot = 'photo_note'").fetchall()
        for (v,) in notes:
            m = re.search(r"\(file: (.+)\)$", v)
            if m:
                key = str(Path(m.group(1)).resolve())
                labels[key] = labels.get(key, "") + " LABEL " + v
        if self.facts is not None:
            for f in self.facts.all():
                for name in re.findall(r"[\w-]+\.(?:jpg|jpeg|png|avif|webp)", f["text"], re.I):
                    for p in self._match_name(name):
                        labels[str(p.resolve())] = labels.get(str(p.resolve()), "") + " LABEL " + f["text"]
        return labels

    def _match_name(self, name: str) -> list[Path]:
        with self.store._lock:
            rows = self.store.conn.execute("SELECT path FROM image_index WHERE LOWER(path) LIKE ?",
                                           (f"%{name.lower()}",)).fetchall()
        return [Path(r[0]) for r in rows]

    def search(self, query: str, k: int = 8, within: Path | None = None) -> list[dict]:
        """Ranked [{path, score, why}]. Scores: labels > named faces > CLIP similarity."""
        words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2 and w not in
                 {"show", "photo", "photos", "picture", "pictures", "image", "images", "the", "and", "with"}]
        with self.store._lock:
            rows = self.store.conn.execute("SELECT path, emb, people FROM image_index").fetchall()
        if within is not None:
            w = str(Path(within).resolve()).lower()
            rows = [r for r in rows if str(Path(r[0]).resolve()).lower().startswith(w)]
        rows = [r for r in rows if Path(r[0]).exists()]
        if not rows:
            return []
        paths = [r[0] for r in rows]
        embs = np.stack([np.frombuffer(r[1], np.float16).astype(np.float32) for r in rows])
        t = self.models.clip_text(f"a photo of {query}")
        clip = embs @ t                                         # cosine, ~0.15-0.35
        named = {}
        if self.people is not None:
            for p in self.people.list():
                if p["name"]:
                    named[str(p["id"])] = p["name"].lower()
        labels = self._labels()
        out = []
        for i, path in enumerate(paths):
            score = float(clip[i]) * 10                         # ~1.5-3.5
            why = []
            lab = labels.get(str(Path(path).resolve()), "").lower()
            hit = sum(w in lab for w in words)
            if hit and "label" in lab:
                score += 6 + hit
                why.append("labelled")
            elif hit:
                score += 1.0 * hit
                why.append("caption")
            ppl = [x for x in (rows[i][2] or "").split(",") if x]
            for pid in ppl:
                if named.get(pid) and any(w in named[pid] or named[pid] in w for w in words):
                    score += 4
                    why.append(f"face: {named[pid]}")
            out.append({"path": path, "score": round(score, 3), "why": ", ".join(why) or "looks similar"})
        out.sort(key=lambda r: -r["score"])
        return out[:k]

    @staticmethod
    def confident(results: list[dict]) -> bool:
        """True when the best result is clearly ahead (labelled/face match, or a big margin)."""
        if not results:
            return False
        if "labelled" in results[0]["why"] or "face:" in results[0]["why"]:
            return len(results) == 1 or results[0]["score"] - results[1]["score"] > 1.5
        return len(results) > 1 and results[0]["score"] - results[1]["score"] > 0.6
