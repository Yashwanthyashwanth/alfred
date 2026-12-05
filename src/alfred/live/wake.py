"""Wake word "Alfred", the way phones do it: cheap always-on stage, bigger check only on speech.

Stage 1 (always on, ~1% of one CPU core): WebRTC voice-activity detection on 30 ms mic frames.
Silence and background noise cost almost nothing and are thrown away immediately.

Stage 2 (only when someone actually spoke a short phrase): faster-whisper "tiny" on the CPU
(int8) transcribes that phrase, biased towards the word "Alfred", and checks for it (English or
Kannada spelling, plus common mishearings). No GPU, no network; audio never leaves the laptop
and is not stored. Phrases longer than a few seconds are skipped (that's conversation, not a
wake-up call).

When the word is heard, `on_wake(rest)` is called with whatever followed it ("Alfred, play some
music" -> "play some music"), so the request isn't lost while Live connects.
"""

from __future__ import annotations

import queue
import re
import threading
import time

import numpy as np

RATE = 16000
FRAME_MS = 30
FRAME = RATE * FRAME_MS // 1000          # 480 samples
WAKE_RE = re.compile(r"\b(?:al+\s?-?\s?f+r+e+d+|alfread|elfred|alford)\b|ಆಲ್ಫ್ರೆಡ್|ಅಲ್ಫ್ರೆಡ್", re.I)


def find_wake(text: str) -> str | None:
    """Return the text after the wake word, '' if only the wake word, None if absent."""
    m = WAKE_RE.search(text or "")
    if not m:
        return None
    return text[m.end():].strip(" ,.!?-:").strip()


class WakeListener:
    def __init__(self, on_wake, device=None, aggressiveness: int = 2, min_speech_ms: int = 240,
                 max_phrase_s: float = 6.0, end_silence_ms: int = 450, model: str = "tiny"):
        self.on_wake = on_wake
        self.device = device
        self.aggressiveness = aggressiveness
        self.min_speech_frames = min_speech_ms // FRAME_MS
        self.max_phrase_frames = int(max_phrase_s * 1000 / FRAME_MS)
        self.end_silence_frames = end_silence_ms // FRAME_MS
        self.model_name = model
        self.paused = threading.Event()        # set while Live is talking with the mic
        self._stop = threading.Event()
        self._frames: queue.Queue = queue.Queue(maxsize=400)
        self._phrases: queue.Queue = queue.Queue(maxsize=4)
        self._threads: list[threading.Thread] = []
        self._stream = None
        self._model = None
        self.stats = {"phrases": 0, "checked": 0, "wakes": 0, "last_text": "", "last_check_ms": 0.0}

    @property
    def running(self) -> bool:
        return any(t.is_alive() for t in self._threads)

    # ---- lifecycle --------------------------------------------------------------------------

    def start(self) -> None:
        if self.running:
            return
        import sounddevice as sd
        self._stop.clear()

        def cb(indata, frames, t, status):
            if not self.paused.is_set():
                try:
                    self._frames.put_nowait(bytes(indata))
                except queue.Full:
                    pass
        self._stream = sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16",
                                         blocksize=FRAME, device=self.device, callback=cb)
        self._stream.start()
        self._threads = [threading.Thread(target=self._vad_loop, daemon=True, name="wake-vad"),
                         threading.Thread(target=self._asr_loop, daemon=True, name="wake-asr")]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def pause(self) -> None:
        self.paused.set()
        with self._frames.mutex:
            self._frames.queue.clear()

    def resume(self) -> None:
        self.paused.clear()

    # ---- stage 1: voice activity ------------------------------------------------------------

    def _vad_loop(self) -> None:
        import webrtcvad
        vad = webrtcvad.Vad(self.aggressiveness)
        voiced: list[bytes] = []
        pre = []                 # a little audio from just before speech started
        silence = 0
        speech = 0
        while not self._stop.is_set():
            try:
                fr = self._frames.get(timeout=0.5)
            except queue.Empty:
                continue
            if len(fr) != FRAME * 2:
                continue
            is_speech = vad.is_speech(fr, RATE)
            if not voiced:
                pre = (pre + [fr])[-8:]
                if is_speech:
                    voiced = list(pre)
                    speech, silence = 1, 0
                continue
            voiced.append(fr)
            if is_speech:
                speech += 1
                silence = 0
            else:
                silence += 1
            too_long = len(voiced) > self.max_phrase_frames
            if silence >= self.end_silence_frames or too_long:
                if speech >= self.min_speech_frames and not too_long:
                    self.stats["phrases"] += 1
                    try:
                        self._phrases.put_nowait(b"".join(voiced))
                    except queue.Full:
                        pass
                voiced, pre, speech, silence = [], [], 0, 0

    # ---- stage 2: is it "Alfred"? -----------------------------------------------------------

    def _load(self):
        if self._model is None:
            from faster_whisper import WhisperModel
            self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8", cpu_threads=2)
        return self._model

    def check(self, pcm16: bytes) -> str | None:
        """Transcribe one short phrase and look for the wake word. Public for tests."""
        audio = np.frombuffer(pcm16, np.int16).astype(np.float32) / 32768.0
        t = time.perf_counter()
        segs, _ = self._load().transcribe(audio, beam_size=1, vad_filter=False,
                                          condition_on_previous_text=False,
                                          initial_prompt="Alfred,", without_timestamps=True)
        text = " ".join(s.text.strip() for s in segs).strip()
        self.stats["checked"] += 1
        self.stats["last_text"] = text
        self.stats["last_check_ms"] = (time.perf_counter() - t) * 1000
        return find_wake(text)

    def _asr_loop(self) -> None:
        while not self._stop.is_set():
            try:
                pcm = self._phrases.get(timeout=0.5)
            except queue.Empty:
                continue
            if self.paused.is_set():
                continue
            try:
                rest = self.check(pcm)
            except Exception:
                continue
            if rest is not None and not self.paused.is_set():
                self.stats["wakes"] += 1
                self.pause()            # Live takes the mic until it goes back to sleep
                try:
                    self.on_wake(rest)
                except Exception:
                    self.resume()
