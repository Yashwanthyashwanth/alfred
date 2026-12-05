"""Webcam capture with a keyframe gate. Only frames that differ meaningfully are kept.

The design gates on SigLIP 2 embedding distance; this first cut uses a cheap pixel
difference on a 64x36 thumbnail, which needs no GPU and catches the same big changes
(someone enters, new clothes, new object in hand).
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np


class KeyframeGate:
    """Pure logic: decide whether to keep a frame. Testable without a camera."""

    def __init__(self, threshold: float = 0.08, max_gap_s: float = 30.0):
        self.threshold = threshold
        self.max_gap_s = max_gap_s
        self.last_thumb: np.ndarray | None = None
        self.last_ts = 0.0

    @staticmethod
    def thumb(gray: np.ndarray) -> np.ndarray:
        h, w = gray.shape[:2]
        ys = np.linspace(0, h - 1, 36).astype(int)
        xs = np.linspace(0, w - 1, 64).astype(int)
        return gray[np.ix_(ys, xs)].astype(np.float32) / 255.0

    def should_keep(self, gray: np.ndarray, ts: float, person_present: bool = True) -> bool:
        t = self.thumb(gray)
        if self.last_thumb is None:
            keep = True
        else:
            diff = float(np.abs(t - self.last_thumb).mean())
            keep = diff >= self.threshold or (person_present and ts - self.last_ts >= self.max_gap_s)
        if keep:
            self.last_thumb, self.last_ts = t, ts
        return keep


def save_image(rgb: np.ndarray, path: Path, fmt: str = "avif") -> Path:
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.fromarray(rgb)
    if fmt == "avif":
        try:
            out = path.with_suffix(".avif")
            img.save(out, quality=60)
            return out
        except Exception:
            pass  # Pillow built without AVIF; fall back to JPEG
    out = path.with_suffix(".jpg")
    img.save(out, quality=85)
    return out


class Camera:
    def __init__(self, store, cfg, on_keyframe=None):
        import cv2
        self.cv2 = cv2
        self.store = store
        self.data_dir = cfg.data_dir
        self.fps = float(cfg.get("vision.fps", 2))
        self.fmt = cfg.get("vision.image_format", "avif")
        self.gate = KeyframeGate(float(cfg.get("vision.keyframe_threshold", 0.08)),
                                 float(cfg.get("vision.max_gap_s", 30)))
        backend = cv2.CAP_MSMF if sys.platform == "win32" else cv2.CAP_ANY
        self.cap = cv2.VideoCapture(int(cfg.get("vision.camera_index", 0)), backend)
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(cfg.get("vision.width", 1280)))
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(cfg.get("vision.height", 720)))
        if not self.cap.isOpened():
            raise RuntimeError("could not open the camera (check Windows camera privacy settings)")
        self.faces = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        self.on_keyframe = on_keyframe
        self.running = False
        self.paused = False

    def person_present(self, gray) -> bool:
        small = self.cv2.resize(gray, (320, 180))
        return len(self.faces.detectMultiScale(small, 1.1, 5, minSize=(24, 24))) > 0

    def run(self) -> None:
        self.running = True
        period = 1.0 / self.fps
        while self.running:
            t_start = time.time()
            ok, bgr = self.cap.read()
            if not ok:
                time.sleep(0.5)
                continue
            if self.paused:
                time.sleep(period)
                continue
            gray = self.cv2.cvtColor(bgr, self.cv2.COLOR_BGR2GRAY)
            present = self.person_present(gray)
            if self.gate.should_keep(gray, t_start, present):
                rgb = self.cv2.cvtColor(bgr, self.cv2.COLOR_BGR2RGB)
                day = time.strftime("%Y-%m-%d", time.localtime(t_start))
                rel = Path("frames") / day / time.strftime("%H%M%S", time.localtime(t_start))
                out = save_image(rgb, self.data_dir / rel, self.fmt)
                fid = self.store.add_frame(str(out.relative_to(self.data_dir)), ts=t_start,
                                           person_present=present)
                if self.on_keyframe:
                    self.on_keyframe(fid, out)
            time.sleep(max(0.0, period - (time.time() - t_start)))
        self.cap.release()

    def stop(self) -> None:
        self.running = False
