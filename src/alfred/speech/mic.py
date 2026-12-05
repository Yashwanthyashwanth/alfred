"""Microphone capture and VAD segmentation (WASAPI via sounddevice, WebRTC VAD)."""

from __future__ import annotations

import collections
import queue
import threading
import time
from dataclasses import dataclass
from typing import Iterator

import numpy as np

SAMPLE_RATE = 16000
FRAME_MS = 30
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000


@dataclass
class Utterance:
    audio: np.ndarray       # float32 mono 16 kHz
    ts_start: float
    ts_end: float


class Segmenter:
    """Turns a stream of 30 ms int16 frames into utterances. Pure logic, testable."""

    def __init__(self, is_speech, silence_ms: int = 600, min_speech_ms: int = 300,
                 preroll_ms: int = 300, max_utterance_s: float = 30.0):
        self.is_speech = is_speech
        self.silence_frames = silence_ms // FRAME_MS
        self.min_frames = min_speech_ms // FRAME_MS
        self.max_frames = int(max_utterance_s * 1000 / FRAME_MS)
        self.preroll: collections.deque = collections.deque(maxlen=preroll_ms // FRAME_MS)
        self.buf: list[bytes] = []
        self.silence = 0
        self.voiced = 0
        self.t0 = 0.0

    def push(self, frame: bytes, ts: float) -> Utterance | None:
        speech = self.is_speech(frame)
        if not self.buf:
            self.preroll.append(frame)
            if speech:
                self.buf = list(self.preroll)
                self.t0 = ts - len(self.buf) * FRAME_MS / 1000
                self.silence, self.voiced = 0, 1
            return None
        self.buf.append(frame)
        if speech:
            self.voiced += 1
            self.silence = 0
        else:
            self.silence += 1
        if self.silence >= self.silence_frames or len(self.buf) >= self.max_frames:
            frames, voiced = self.buf, self.voiced
            self.buf, self.preroll = [], collections.deque(maxlen=self.preroll.maxlen)
            if voiced < self.min_frames:
                return None
            pcm = np.frombuffer(b"".join(frames), dtype=np.int16).astype(np.float32) / 32768.0
            return Utterance(pcm, self.t0, ts)
        return None


class Microphone:
    """Background capture; iterate to get utterances. Call mute() while Alfred speaks."""

    def __init__(self, device=None, aggressiveness: int = 2, silence_ms: int = 600):
        import webrtcvad
        self.vad = webrtcvad.Vad(int(aggressiveness))
        self.device = device if device not in ("", None) else None
        self.segmenter = Segmenter(lambda f: self.vad.is_speech(f, SAMPLE_RATE), silence_ms)
        self.frames: queue.Queue[tuple[bytes, float]] = queue.Queue()
        self._muted = threading.Event()
        self._stream = None

    def _callback(self, indata, frames, t, status):  # runs on the audio thread
        if not self._muted.is_set():
            self.frames.put((bytes(indata), time.time()))

    def start(self) -> None:
        import sounddevice as sd
        dev = int(self.device) if isinstance(self.device, str) and self.device.isdigit() else self.device
        self._stream = sd.RawInputStream(samplerate=SAMPLE_RATE, blocksize=FRAME_SAMPLES,
                                         channels=1, dtype="int16", device=dev,
                                         callback=self._callback)
        self._stream.start()

    def stop(self) -> None:
        if self._stream:
            self._stream.stop()
            self._stream.close()

    def mute(self) -> None:
        self._muted.set()

    def unmute(self) -> None:
        # drop anything captured while muted (Alfred's own voice)
        while not self.frames.empty():
            self.frames.get_nowait()
        self.segmenter.buf = []
        self._muted.clear()

    def utterances(self) -> Iterator[Utterance]:
        while True:
            frame, ts = self.frames.get()
            if len(frame) != FRAME_SAMPLES * 2:
                continue
            if (u := self.segmenter.push(frame, ts)) is not None:
                yield u


def save_audio(audio: np.ndarray, path) -> str:
    """Store speech as Ogg Opus (~24 kbps); fall back to FLAC if libsndfile lacks Opus."""
    from pathlib import Path

    import soundfile as sf
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        out = path.with_suffix(".ogg")
        sf.write(out, audio, SAMPLE_RATE, format="OGG", subtype="OPUS")
    except Exception:
        out = path.with_suffix(".flac")
        sf.write(out, audio, SAMPLE_RATE, format="FLAC")
    return str(out)
