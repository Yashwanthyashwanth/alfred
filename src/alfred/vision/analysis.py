"""Scene analysis: what is in front of the camera, every second, on the local GPU.

* Objects: YOLO-World (open vocabulary, so it can look for keys, wallet, passport...).
* Activity tags: CLIP ViT-B/32 zero-shot against a list of activities and scenes.
* People: YuNet face detection + SFace face embeddings (OpenCV), matched to people the user
  has named. Faces that match nobody become "unknown person N" until the user names them.

Nothing is logged for a repeat. A thing must be seen in 2 of the last 3 looks to count as
having appeared, and missing for `gone_after` looks to count as gone, so a hand passing in
front of the camera doesn't create entries. Each change is written to memory as observation
rows (object / person / activity) plus one captioned, full-quality frame from the camera
history, which keyword search and Alfred's memory_search can find later.
"""

from __future__ import annotations

import threading
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

OBJECTS = ["person", "cup", "mug", "glass", "bottle", "cell phone", "laptop", "keys", "wallet",
           "passport", "glasses", "sunglasses", "book", "remote control", "headphones", "earphones",
           "bag", "backpack", "umbrella", "watch", "plate", "food", "pen", "notebook", "charger",
           "tablet", "camera", "medicine", "water bottle", "cat", "dog"]
TAGS = ["a person drinking", "a person eating", "a person talking on a phone",
        "a person typing on a laptop", "a person reading",
        "a person writing", "a person watching a screen", "a person exercising",
        "a person sitting at a desk looking at the camera", "a person relaxing on a couch",
        "a person sleeping", "a person sitting and talking", "two or more people talking",
        "an empty room", "a dark room"]
FACE_MATCH = 0.42       # SFace cosine to a person's nearest stored face: confidently them
FACE_STRANGER = 0.30    # below this to everyone: a stranger; in between: unsure, no name given
FACE_MARGIN = 0.05      # the best person must beat the runner-up by this much
FACE_LEARN = 0.50       # only clear matches are added to a person's samples (no drift)
FACE_DUPLICATE = 0.92   # a sample this close to a stored one adds nothing new
STRANGER_SIGHTINGS = 3  # a stranger becomes "unknown person N" after this many sightings in 60 s
TAG_MIN = 0.55          # CLIP softmax probability needed for a tag to count


@dataclass
class Look:
    objects: dict[str, float] = field(default_factory=dict)
    tag: tuple[str, float] | None = None
    people: list[tuple[int, str]] = field(default_factory=list)      # (person_id, display name)
    face_crops: dict[int, np.ndarray] = field(default_factory=dict)
    unrecognised: int = 0                                            # faces matched to nobody (yet)


# ---- people ------------------------------------------------------------------------------

PEOPLE_SCHEMA = """
CREATE TABLE IF NOT EXISTS person (
    id INTEGER PRIMARY KEY,
    name TEXT,                       -- NULL until the user names them
    created REAL NOT NULL,
    last_seen REAL
);
CREATE TABLE IF NOT EXISTS face (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
    ts REAL NOT NULL,
    embedding BLOB NOT NULL,         -- 128 float32, L2-normalised
    thumb TEXT                       -- face crop under data/faces
);
CREATE INDEX IF NOT EXISTS face_person ON face(person_id);
"""


class People:
    MAX_FACES = 20   # embeddings kept per person (newest), enough to recognise different angles

    def __init__(self, store, data_dir: Path):
        self.store = store
        self.conn = store.conn
        self.lock = store._lock
        self.data_dir = Path(data_dir)
        with self.lock, self.conn:
            self.conn.executescript(PEOPLE_SCHEMA)
        self._cache: dict[int, np.ndarray] | None = None
        self._pending: list[tuple[float, np.ndarray, object]] = []   # recent stranger sightings

    def display(self, pid: int | None, name: str | None) -> str:
        if pid is None:
            return "someone I don't recognise"
        return name or f"unknown person {pid}"

    def _faces(self) -> dict[int, np.ndarray]:
        """person id -> stored face samples (n x 128, L2-normalised)."""
        if self._cache is None:
            groups: dict[int, list[np.ndarray]] = {}
            with self.lock:
                for pid, blob in self.conn.execute("SELECT person_id, embedding FROM face"):
                    groups.setdefault(pid, []).append(np.frombuffer(blob, np.float32))
            self._cache = {}
            for pid, vs in groups.items():
                m = np.stack(vs)
                self._cache[pid] = m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-9)
        return self._cache

    def scores(self, emb: np.ndarray) -> list[tuple[int, float]]:
        """Each person's similarity to `emb` (nearest stored face), best first."""
        emb = (emb / (np.linalg.norm(emb) or 1)).astype(np.float32)
        return sorted(((pid, float((m @ emb).max())) for pid, m in self._faces().items()), key=lambda x: -x[1])

    def identify(self, emb: np.ndarray, crop: np.ndarray | None = None, ts: float | None = None,
                 learn: bool = True, create: bool = True) -> tuple[int | None, str | None, float]:
        """(person id, name, score). id None = not recognised: never a guess.

        Confident only when the nearest stored face is close (FACE_MATCH) and clearly closer than
        anyone else's. A face far from everyone, seen STRANGER_SIGHTINGS times within a minute,
        becomes a new "unknown person N" (create=True); one-off blurry frames create nobody."""
        emb = (emb / (np.linalg.norm(emb) or 1)).astype(np.float32)
        now = ts or time.time()
        ranked = self.scores(emb)
        best, score = ranked[0] if ranked else (None, -1.0)
        runner = ranked[1][1] if len(ranked) > 1 else -1.0
        if best is not None and score >= FACE_MATCH and score - runner >= FACE_MARGIN:
            if learn and score >= FACE_LEARN:
                self._add_face(best, emb, crop, now)
            with self.lock, self.conn:
                self.conn.execute("UPDATE person SET last_seen = ? WHERE id = ?", (now, best))
                name = self.conn.execute("SELECT name FROM person WHERE id = ?", (best,)).fetchone()[0]
            return best, name, score
        if create and score < FACE_STRANGER:
            pid = self._stranger(emb, crop, now)
            if pid is not None:
                return pid, None, 1.0
        return None, None, score

    def _stranger(self, emb, crop, now: float) -> int | None:
        """Remember a stranger sighting; make them a person once seen consistently."""
        self._pending = [p for p in self._pending if now - p[0] < 60] + [(now, emb, crop)]
        same = [p for p in self._pending if float(p[1] @ emb) >= FACE_MATCH]
        if len(same) < STRANGER_SIGHTINGS:
            return None
        return self._create(same, now)

    def _create(self, sightings, now: float) -> int:
        with self.lock, self.conn:
            pid = self.conn.execute("INSERT INTO person(created, last_seen) VALUES (?, ?)", (now, now)).lastrowid
        for t, e, c in sightings:
            self._add_face(pid, e, c, t)
        ids = {id(s) for s in sightings}
        self._pending = [p for p in self._pending if id(p) not in ids]
        return pid

    def adopt_stranger(self) -> int | None:
        """The stranger seen most recently (even briefly) as a new person, so they can be named."""
        now = time.time()
        recent = [p for p in self._pending if now - p[0] < 120]
        if not recent:
            return None
        last = recent[-1][1]
        return self._create([p for p in recent if float(p[1] @ last) >= FACE_MATCH], now)

    def _add_face(self, pid: int, emb: np.ndarray, crop, ts: float) -> None:
        stored = self._faces().get(pid)
        if stored is not None and len(stored) and float((stored @ emb).max()) >= FACE_DUPLICATE:
            return   # nearly identical to a sample we have: keep the set varied (angles, light)
        thumb = None
        if crop is not None:
            import cv2
            p = self.data_dir / "faces" / f"{pid}" / f"{int(ts * 1000)}.jpg"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes())
            thumb = p.relative_to(self.data_dir).as_posix()
        with self.lock, self.conn:
            self.conn.execute("INSERT INTO face(person_id, ts, embedding, thumb) VALUES (?,?,?,?)",
                              (pid, ts, emb.tobytes(), thumb))
            rows = self.conn.execute("SELECT id, thumb, embedding FROM face WHERE person_id = ?", (pid,)).fetchall()
            if len(rows) > self.MAX_FACES:
                # drop the most redundant sample (closest to the others), not the oldest
                m = np.stack([np.frombuffer(r[2], np.float32) for r in rows])
                m = m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-9)
                sim = m @ m.T
                np.fill_diagonal(sim, 0)
                fid, th, _ = rows[int(sim.mean(axis=1).argmax())]
                self.conn.execute("DELETE FROM face WHERE id = ?", (fid,))
                if th:
                    (self.data_dir / th).unlink(missing_ok=True)
        self._cache = None

    def list(self) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT p.id, p.name, p.created, p.last_seen, COUNT(f.id), "
                "(SELECT thumb FROM face WHERE person_id = p.id ORDER BY ts DESC LIMIT 1) "
                "FROM person p LEFT JOIN face f ON f.person_id = p.id GROUP BY p.id "
                "ORDER BY p.name IS NULL, p.last_seen DESC").fetchall()
        return [{"id": r[0], "name": r[1], "display": self.display(r[0], r[1]), "created": r[2],
                 "last_seen": r[3], "faces": r[4], "thumb": r[5]} for r in rows]

    def rename(self, pid: int, name: str) -> int:
        """Name a person. Naming two groups the same merges them. Returns the surviving id."""
        name = name.strip()
        with self.lock, self.conn:
            other = self.conn.execute("SELECT id FROM person WHERE LOWER(name) = LOWER(?) AND id != ?",
                                      (name, pid)).fetchone()
            if other:
                keep = other[0]
                self.conn.execute("UPDATE face SET person_id = ? WHERE person_id = ?", (keep, pid))
                self.conn.execute("UPDATE observation SET subject = ? WHERE subject = ?",
                                  (f"person:{keep}", f"person:{pid}"))
                self.conn.execute("DELETE FROM person WHERE id = ?", (pid,))
                pid = keep
            self.conn.execute("UPDATE person SET name = ? WHERE id = ?", (name, pid))
            self.conn.execute("UPDATE observation SET value = ? WHERE subject = ? AND slot = 'person'",
                              (name, f"person:{pid}"))
        self._cache = None
        return pid

    def delete(self, pid: int) -> dict:
        """Forget a person completely: faces, face crops, and every memory entry about them."""
        with self.lock, self.conn:
            row = self.conn.execute("SELECT name FROM person WHERE id = ?", (pid,)).fetchone()
            disp = self.display(pid, row[0] if row else None)
            # scrub the name from frame captions too (the frames themselves stay)
            self.conn.execute("UPDATE frame SET caption = REPLACE(caption, ?, 'a person') "
                              "WHERE caption LIKE ?", (disp, f"%{disp}%"))
            thumbs = [t for (t,) in self.conn.execute("SELECT thumb FROM face WHERE person_id = ?", (pid,)) if t]
            n_obs = self.conn.execute("DELETE FROM observation WHERE subject = ?", (f"person:{pid}",)).rowcount
            n_faces = self.conn.execute("DELETE FROM face WHERE person_id = ?", (pid,)).rowcount
            self.conn.execute("DELETE FROM person WHERE id = ?", (pid,))
        for t in thumbs:
            (self.data_dir / t).unlink(missing_ok=True)
        d = self.data_dir / "faces" / str(pid)
        if d.exists() and not any(d.iterdir()):
            d.rmdir()
        self._cache = None
        return {"faces": n_faces, "memories": n_obs}


def blurry(crop: np.ndarray, min_sharpness: float = 50.0) -> bool:
    """True for a face crop too blurred to recognise (variance of the Laplacian)."""
    import cv2
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    return float(cv2.Laplacian(gray, cv2.CV_64F).var()) < min_sharpness


# ---- models -------------------------------------------------------------------------------

class Models:
    """Lazy-loaded local models (about 0.4 GB of VRAM together)."""

    def __init__(self, models_dir: Path, objects: list[str], tags: list[str], device: str = "cuda"):
        self.dir = Path(models_dir)
        self.object_names = objects
        self.tag_names = tags
        self.device = device
        self._yolo = self._clip = self._face = None
        import threading
        self.lock = threading.RLock()   # analyzer, image index and Live share these models

    FILES = {
        "face_detection_yunet_2023mar.onnx":
            "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        "face_recognition_sface_2021dec.onnx":
            "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        "yolov8s-worldv2.pt":
            "https://github.com/ultralytics/assets/releases/download/v8.4.0/yolov8s-worldv2.pt",
    }

    def _fetch(self) -> None:
        """First run: download the small model files (~63 MB) into models/."""
        import urllib.request
        self.dir.mkdir(parents=True, exist_ok=True)
        for name, url in self.FILES.items():
            p = self.dir / name
            if not p.exists():
                tmp = p.with_suffix(p.suffix + ".part")
                urllib.request.urlretrieve(url, tmp)
                tmp.replace(p)

    def _load(self):
        import cv2
        import torch
        self._fetch()
        dev = self.device if torch.cuda.is_available() else "cpu"
        if self._yolo is None:
            from ultralytics import YOLOWorld
            self._yolo = YOLOWorld(str(self.dir / "yolov8s-worldv2.pt"))
            self._yolo.set_classes(self.object_names)
            self._dev = 0 if dev == "cuda" else "cpu"
        if self._clip is None:
            import clip
            model, pre = clip.load("ViT-B/32", device=dev)
            with torch.no_grad():
                t = model.encode_text(clip.tokenize(self.tag_names).to(dev))
                t = t / t.norm(dim=-1, keepdim=True)
            self._clip = (model, pre, t, dev)
        if self._face is None:
            det = cv2.FaceDetectorYN.create(str(self.dir / "face_detection_yunet_2023mar.onnx"), "",
                                            (320, 320), 0.85)
            rec = cv2.FaceRecognizerSF.create(str(self.dir / "face_recognition_sface_2021dec.onnx"), "")
            self._face = (det, rec)

    def objects(self, *a, **k):
        with self.lock:
            return self._objects(*a, **k)

    def _objects(self, frame) -> dict[str, float]:
        self._load()
        r = self._yolo.predict(frame, verbose=False, device=self._dev, conf=0.30)[0]
        out: dict[str, float] = {}
        for c, s in zip(r.boxes.cls.tolist(), r.boxes.conf.tolist()):
            n = r.names[int(c)]
            out[n] = max(out.get(n, 0.0), float(s))
        return out

    def clip_image(self, *a, **k):
        with self.lock:
            return self._clip_image(*a, **k)

    def _clip_image(self, frame) -> np.ndarray:
        """CLIP image embedding (512, L2-normalised) for search."""
        import cv2
        import torch
        from PIL import Image
        self._load()
        model, pre, _, dev = self._clip
        with torch.no_grad():
            f = model.encode_image(pre(Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))).unsqueeze(0).to(dev))
            f = f / f.norm(dim=-1, keepdim=True)
        return f[0].float().cpu().numpy()

    def clip_text(self, *a, **k):
        with self.lock:
            return self._clip_text(*a, **k)

    def _clip_text(self, text: str) -> np.ndarray:
        import clip
        import torch
        self._load()
        model, _, _, dev = self._clip
        with torch.no_grad():
            t = model.encode_text(clip.tokenize([text[:200]], truncate=True).to(dev))
            t = t / t.norm(dim=-1, keepdim=True)
        return t[0].float().cpu().numpy()

    def tag(self, *a, **k):
        with self.lock:
            return self._tag(*a, **k)

    def _tag(self, frame) -> tuple[str, float]:
        import cv2
        import torch
        from PIL import Image
        self._load()
        model, pre, t, dev = self._clip
        with torch.no_grad():
            f = model.encode_image(pre(Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))).unsqueeze(0).to(dev))
            f = f / f.norm(dim=-1, keepdim=True)
            p = (100 * f @ t.T).softmax(-1)[0].float().cpu().numpy()
        i = int(p.argmax())
        return self.tag_names[i], float(p[i])

    def faces(self, *a, **k):
        with self.lock:
            return self._faces(*a, **k)

    def _faces(self, frame) -> list[tuple[np.ndarray, np.ndarray]]:
        """[(embedding, aligned face crop)] for each clear face."""
        self._load()
        det, rec = self._face
        h, w = frame.shape[:2]
        det.setInputSize((w, h))
        _, faces = det.detect(frame)
        out = []
        for f in faces if faces is not None else []:
            if f[2] < 40 or f[3] < 40:      # too small to recognise reliably
                continue
            crop = rec.alignCrop(frame, f)
            if blurry(crop):                # motion blur gives embeddings that match nobody
                continue
            out.append((rec.feature(crop).flatten().astype(np.float32), crop))
        return out


# ---- the logger ---------------------------------------------------------------------------

def _pretty_tag(tag: str) -> str:
    return tag.replace("a person ", "").replace("two or more people ", "people ")


class SceneAnalyzer:
    def __init__(self, store, data_dir: Path, frame_source, models: Models | None = None,
                 history=None, people: People | None = None, faces_enabled: bool = True, interval_s: float = 1.0,
                 gone_after: int = 5, refresh_s: float = 600.0, on_change=lambda text: None):
        self.store = store
        self.data_dir = Path(data_dir)
        self.frame_source = frame_source
        self.models = models
        self.history = history
        self.faces_enabled = faces_enabled
        self.people = people or People(store, data_dir)   # shared with Live and the image index
        self.interval_s = interval_s
        self.gone_after = gone_after
        self.refresh_s = refresh_s
        self.on_change = on_change
        self.looks: deque[Look] = deque(maxlen=max(3, gone_after))
        self.present: dict[str, float] = {}       # key -> when it was last logged
        self.labels: dict[str, str] = {}          # key -> display label (kept after it scrolls out)
        self.stats = Counter()
        self.last_ms = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.errors: list[str] = []

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if not self.running:
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True, name="scene-analyzer")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def look(self, frame) -> Look:
        m = self.models
        look = Look(objects=m.objects(frame))
        name, p = m.tag(frame)
        if p >= TAG_MIN:
            look.tag = (name, p)
        if self.faces_enabled and look.objects.get("person"):
            for emb, crop in m.faces(frame):
                pid, pname, _ = self.people.identify(emb, crop)
                if pid is None:
                    look.unrecognised += 1
                else:
                    look.people.append((pid, self.people.display(pid, pname)))
        return look

    def _keys(self, look: Look) -> dict[str, str]:
        keys = {f"object:{o}": o for o in look.objects if o != "person"}
        if look.tag:
            keys[f"activity:{look.tag[0]}"] = _pretty_tag(look.tag[0])
        for pid, disp in look.people:
            keys[f"person:{pid}"] = disp
        if look.unrecognised:
            keys["object:person"] = "someone I don't recognise"
        elif look.objects.get("person") and not look.people:
            keys["object:person"] = "a person (face not visible)"
        return keys

    def record(self, look: Look, frame=None, now: float | None = None) -> list[str]:
        """Debounce and log one look. Public so it can be tested without models."""
        now = now if now is not None else time.time()
        self.looks.append(look)
        recent = list(self.looks)
        last3 = recent[-3:]
        counts = Counter(k for lk in last3 for k in self._keys(lk))
        for lk in recent:
            self.labels.update(self._keys(lk))
        labels = self.labels
        appeared = [k for k, n in counts.items() if n >= 2 and k not in self.present]
        refresh = [k for k, n in counts.items() if n >= 2 and k in self.present
                   and now - self.present[k] >= self.refresh_s]
        window = recent[-self.gone_after:]
        gone = [k for k in list(self.present)
                if len(window) >= self.gone_after and all(k not in self._keys(lk) for lk in window)]
        if not (appeared or gone or refresh):
            self.stats["quiet"] += 1
            return []
        changes = []
        fid = None
        current = [labels[k] for k, n in counts.items() if n >= 2]
        caption = ", ".join(sorted(set(current))) if current else "scene empty"
        if self.history is not None and (appeared or refresh):
            kept = self.history.keep_now("analysis", caption, frame)
            fid = kept[0] if kept else None
        for k in appeared + refresh:
            kind = k.split(":", 1)[0]
            subject = k if kind == "person" else "scene"
            self.store.add_observation(kind, labels[k], ts=now, frame_id=fid, subject=subject,
                                       confidence=1.0)
            self.present[k] = now
            if k in appeared:
                changes.append(f"{labels[k]} appeared")
        for k in gone:
            kind = k.split(":", 1)[0]
            self.store.add_observation(f"{kind}_gone", labels.get(k, k.split(":", 1)[1]), ts=now,
                                       subject=k if kind == "person" else "scene")
            del self.present[k]
            changes.append(f"{labels.get(k, k)} gone")
        self.stats["changes"] += len(changes)
        if changes:
            self.on_change("; ".join(changes))
        return changes

    def _loop(self) -> None:
        while not self._stop.is_set():
            t0 = time.time()
            frame = self.frame_source()
            if frame is not None:
                try:
                    look = self.look(frame)
                    self.last_ms = (time.time() - t0) * 1000
                    self.stats["looked"] += 1
                    self.record(look, frame, t0)
                except Exception as e:
                    self.errors.append(f"{time.strftime('%H:%M:%S')} {e}")
                    del self.errors[:-5]
            self._stop.wait(max(0.0, self.interval_s - (time.time() - t0)))
