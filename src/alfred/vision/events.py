"""Event watcher: keep a small photo only when something meaningful changes in front of the camera.

Two stages, so the expensive one runs rarely:

1. A cheap local gate on a tiny blurred grayscale frame (64x36). Static periods cost nothing.
   Fidgeting and small body movements don't count either: the gate fires only when the
   scene has *settled into a new state* that differs from the last recorded state (several
   consecutive frames agree with each other, but not with the baseline). Leaning over and
   coming back never fires; picking up a cup and drinking does.
2. A vision model looks at the candidate and the previous activity and decides whether it
   is a significant change (started drinking, on a phone call, someone arrived, left the
   desk). Only then is a compressed low-res JPEG saved and logged into memory.
"""

from __future__ import annotations

import base64
import json
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

PROMPT = """You watch a home webcam for {user}'s personal assistant and keep a visual diary of \
meaningful moments. Previous recorded state: "{prev}".

Look at the new frame. Describe the current state briefly, then decide whether it is a \
SIGNIFICANT change from the previous state. Significant: a new activity (started drinking or \
eating, started a phone call, started reading, began working on the laptop, stood up and left, \
came back), a new object being used, a person arriving or leaving, lights turned on or off, \
clothes changed. NOT significant: small body movements, posture shifts, head turns, gestures, \
lighting flicker, the same activity continuing.

Return JSON: {{"activity": "...", "people": <int>, "holding": "... or none", \
"significant": true|false, "reason": "..."}}"""

SCHEMA = {
    "type": "object",
    "properties": {
        "activity": {"type": "string"},
        "people": {"type": "integer"},
        "holding": {"type": "string"},
        "significant": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["activity", "people", "holding", "significant", "reason"],
}


def _tiny(frame_bgr) -> np.ndarray:
    import cv2
    g = cv2.cvtColor(cv2.resize(frame_bgr, (64, 36), interpolation=cv2.INTER_AREA),
                     cv2.COLOR_BGR2GRAY)
    return cv2.GaussianBlur(g, (5, 5), 0).astype(np.int16)


def change(a: np.ndarray, b: np.ndarray, pixel_delta: int = 22) -> float:
    """Fraction of tiny-frame pixels that changed noticeably (lighting-normalised)."""
    a = a - a.mean()
    b = b - b.mean()
    return float((np.abs(a - b) > pixel_delta).mean())


class SceneGate:
    """Fires once per new settled scene that differs enough from the baseline."""

    def __init__(self, threshold: float = 0.05, settle_frames: int = 4, settle_max: float = 0.03,
                 cooldown_s: float = 8.0):
        self.threshold = threshold
        self.settle_frames = settle_frames
        self.settle_max = settle_max
        self.cooldown_s = cooldown_s
        self.baseline: np.ndarray | None = None
        self.recent: deque[np.ndarray] = deque(maxlen=settle_frames)
        self.last_fire = 0.0

    def update(self, tiny: np.ndarray, now: float) -> bool:
        self.recent.append(tiny)
        if self.baseline is None:
            self.baseline = tiny
            return True  # first look: record the starting state
        if len(self.recent) < self.settle_frames or now - self.last_fire < self.cooldown_s:
            return False
        frames = list(self.recent)
        settled = all(change(frames[i], frames[i + 1]) <= self.settle_max
                      for i in range(len(frames) - 1))
        if settled and change(self.baseline, tiny) >= self.threshold:
            self.last_fire = now
            return True
        return False

    def accept(self, tiny: np.ndarray) -> None:
        """The judged frame becomes the new baseline, whether or not it was significant."""
        self.baseline = tiny


@dataclass
class Event:
    ts: float
    activity: str
    reason: str
    image: Path
    frame_id: int | None = None


@dataclass
class WatchStats:
    looked: int = 0          # frames seen by the cheap gate
    judged: int = 0          # candidates sent to the vision model
    saved: int = 0           # events kept
    bytes_saved: int = 0
    last_judge_s: float | None = None
    errors: list[str] = field(default_factory=list)


def save_event(store, data_dir: Path, jpeg: bytes | None, title: str, details: str = "",
               source: str = "camera", people: str = "", ts: float | None = None,
               side: int = 320, quality: int = 55, history=None) -> Event:
    """Log an event. With a camera `history`, the frame is kept at full quality (AVIF) and a
    small preview is written for the app; otherwise a small copy of `jpeg` is saved."""
    import cv2
    now = ts or time.time()
    caption = f"event: {title}. {details}".strip()
    if history is not None:
        frame = None
        if source != "camera" and jpeg:
            frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        kept = history.keep_now(source if source != "camera" else "event", caption, frame)
        if kept:
            fid, full, frame = kept
            from .history import write_thumb
            thumb = write_thumb(frame, Path(data_dir) / "thumbs" / (full.stem + ".jpg"), side)
            store.add_observation("event", caption[len("event: "):], ts=now, frame_id=fid)
            if people:
                store.add_observation("people", people, ts=now, frame_id=fid)
            return Event(now, title, details, thumb, fid)
    path = None
    fid = None
    if jpeg:
        img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if img is not None:
            h, w = img.shape[:2]
            s = side / max(h, w)
            if s < 1:
                img = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
            rel = Path("events") / time.strftime("%Y-%m-%d", time.localtime(now)) / \
                time.strftime("%H%M%S", time.localtime(now))
            rel = rel.with_name(rel.name + f"_{source}.jpg")
            path = Path(data_dir) / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes())
            fid = store.add_frame(rel.as_posix(), ts=now, caption=f"event: {title}. {details}".strip())
    store.add_observation("event", f"{title}. {details}".strip(), ts=now, frame_id=fid)
    if people:
        store.add_observation("people", people, ts=now, frame_id=fid)
    return Event(now, title, details, path, fid)


class Judge:
    """Vision model behind the second stage: 'gemini:<model>' or 'ollama:<model>'."""

    def __init__(self, spec: str, ollama_host: str = "http://localhost:11434"):
        self.provider, _, self.model = spec.partition(":")
        self.host = ollama_host
        self.last_usage = None   # usage.Tokens of the last call
        if self.provider == "gemini":
            from google import genai
            key = os.environ.get("GEMINI_API_KEY")
            if not key:
                raise RuntimeError("set GEMINI_API_KEY in .env to use a Gemini model for events")
            self.client = genai.Client(api_key=key)

    def __call__(self, jpeg: bytes, prompt: str) -> dict:
        if self.provider == "gemini":
            from google.genai import types
            r = self.client.models.generate_content(
                model=self.model,
                contents=[types.Part.from_bytes(data=jpeg, mime_type="image/jpeg"), prompt],
                config=types.GenerateContentConfig(response_mime_type="application/json",
                                                   response_json_schema=SCHEMA, temperature=0.1))
            from ..usage import tokens_from_gemini
            self.last_usage = tokens_from_gemini(r.usage_metadata)
            return json.loads(r.text)
        import httpx
        r = httpx.post(f"{self.host}/api/chat", timeout=120, json={
            "model": self.model, "stream": False, "format": SCHEMA, "keep_alive": "2m",
            "options": {"temperature": 0.1},
            "messages": [{"role": "user", "content": prompt,
                          "images": [base64.b64encode(jpeg).decode()]}]})
        r.raise_for_status()
        body = r.json()
        from ..usage import Tokens
        self.last_usage = Tokens(in_text=int(body.get("prompt_eval_count", 0) or 0),
                                 out_text=int(body.get("eval_count", 0) or 0))
        return json.loads(body["message"]["content"])


    def release(self) -> None:
        """Unload a local judge model from Ollama right away (frees RAM/VRAM when stopping)."""
        if self.provider != "ollama":
            return
        try:
            import httpx
            httpx.post(f"{self.host}/api/generate", timeout=5,
                       json={"model": self.model, "keep_alive": 0})
        except Exception:
            pass


class EventWatcher:
    def __init__(self, store, data_dir: Path, frame_source, judge: Judge, user: str = "the user",
                 interval_s: float = 0.5, photo_side: int = 320, photo_quality: int = 55,
                 gate: SceneGate | None = None, on_event=None, usage=None, history=None):
        self.store = store
        self.data_dir = Path(data_dir)
        self.frame_source = frame_source   # () -> BGR ndarray or None
        self.judge = judge
        self.user = user
        self.interval_s = interval_s
        self.photo_side = photo_side
        self.photo_quality = photo_quality
        self.gate = gate or SceneGate()
        self.on_event = on_event or (lambda ev: None)
        self.usage = usage   # usage.UsageLog, optional
        self.history = history   # vision.history.FrameHistory, optional
        self.prev = "nothing recorded yet"
        self.stats = WatchStats()
        self.events: deque[Event] = deque(maxlen=50)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if not self.running:
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True, name="event-watcher")
            self._thread.start()

    def stop(self, wait: float = 0.0) -> None:
        self._stop.set()
        if wait and self._thread is not None:
            self._thread.join(timeout=wait)

    def carry_over(self, old: "EventWatcher | None") -> None:
        """Continue from a previous watcher (toggling off/on shouldn't re-judge the same scene)."""
        if old is None:
            return
        self.gate.baseline = old.gate.baseline
        self.prev = old.prev
        self.events = old.events

    def _encode(self, frame, side: int, quality: int) -> bytes:
        import cv2
        h, w = frame.shape[:2]
        s = side / max(h, w)
        small = cv2.resize(frame, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA) if s < 1 else frame
        return cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()

    def check(self, frame, now: float | None = None) -> Event | None:
        """Run both stages on one frame. Public so it can be tested without a camera."""
        now = now if now is not None else time.time()
        self.stats.looked += 1
        tiny = _tiny(frame)
        if not self.gate.update(tiny, now):
            return None
        self.stats.judged += 1
        t0 = time.perf_counter()
        verdict = self.judge(self._encode(frame, 512, 75),
                             PROMPT.format(user=self.user, prev=self.prev))
        self.stats.last_judge_s = time.perf_counter() - t0
        if self.usage is not None:
            try:
                self.usage.record(self.judge.provider, self.judge.model, "event_judge",
                                  self.judge.last_usage, duration_ms=self.stats.last_judge_s * 1000,
                                  request=f"previous: {self.prev}",
                                  response=json.dumps(verdict)[:500])
            except Exception:
                pass
        self.gate.accept(tiny)
        first = self.prev == "nothing recorded yet"
        activity = str(verdict.get("activity", "")).strip() or "unknown"
        if not (verdict.get("significant") or first):
            return None
        self.prev = activity
        people = verdict.get("people")
        if self.history is not None:   # full-quality frame in the history, small preview for the app
            from .history import write_thumb
            fid, full, _ = self.history.keep_now("event", f"event: {activity}", frame)
            path = write_thumb(frame, self.data_dir / "thumbs" / (full.stem + ".jpg"), self.photo_side)
            jpg = full.read_bytes()
        else:
            jpg = self._encode(frame, self.photo_side, self.photo_quality)
            rel = Path("events") / time.strftime("%Y-%m-%d", time.localtime(now)) / \
                time.strftime("%H%M%S.jpg", time.localtime(now))
            path = self.data_dir / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(jpg)
            fid = self.store.add_frame(rel.as_posix(), ts=now, caption=f"event: {activity}",
                                       person_present=bool(people) if people is not None else None)
        self.store.add_observation("activity", activity, ts=now, frame_id=fid)
        holding = str(verdict.get("holding", "")).strip()
        if holding and not re.fullmatch(r"(none|nothing|n/?a|null)\.?", holding, re.I):
            self.store.add_observation("holding", holding, ts=now, frame_id=fid)
        ev = Event(now, activity, str(verdict.get("reason", "")), path, fid)
        self.stats.saved += 1
        self.stats.bytes_saved += len(jpg)
        self.events.appendleft(ev)
        self.on_event(ev)
        return ev

    def _loop(self) -> None:
        while not self._stop.is_set():
            frame = self.frame_source()
            if self._stop.is_set():
                break
            if frame is not None:
                try:
                    self.check(frame)
                except Exception as e:  # network/model hiccup: note it, keep watching
                    self.stats.errors.append(f"{time.strftime('%H:%M:%S')} {e}")
                    del self.stats.errors[:-5]
            self._stop.wait(self.interval_s)
        if self.judge is not None:
            self.judge.release()
