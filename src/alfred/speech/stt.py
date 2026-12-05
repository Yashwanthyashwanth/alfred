"""Speech to text. First cut: faster-whisper large-v3-turbo for both Kannada and English.

The design routes Kannada to IndicConformer and English to Parakeet, with Whisper as the
mixed-speech candidate. Whisper alone is the simplest starting point and is what the
phase-1 bake-off measures the others against. Swap models behind `transcribe()`.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class Transcript:
    text: str
    lang: str
    lang_prob: float


class WhisperSTT:
    def __init__(self, model: str = "large-v3-turbo", device: str = "auto",
                 compute_type: str = "auto", languages: list[str] | None = None):
        from faster_whisper import WhisperModel
        self.languages = languages or ["kn", "en"]
        last_err = None
        for dev in (["cuda", "cpu"] if device == "auto" else [device]):
            ct = compute_type
            if ct == "auto":
                ct = "int8_float16" if dev == "cuda" else "int8"
            try:
                self.model = WhisperModel(model, device=dev, compute_type=ct)
                self.device = dev
                # force a tiny run so CUDA/cuDNN problems surface now, not mid-conversation
                list(self.model.transcribe(np.zeros(16000, dtype=np.float32), language="en")[0])
                break
            except Exception as e:  # missing CUDA libs, unsupported GPU, etc.
                last_err = e
        else:
            raise RuntimeError(f"could not load Whisper: {last_err}")

    def _detect(self, audio: np.ndarray) -> tuple[str, float]:
        try:
            lang, prob, all_probs = self.model.detect_language(audio[: 16000 * 3])
            allowed = [(l, p) for l, p in all_probs if l in self.languages]
            if allowed:
                return max(allowed, key=lambda x: x[1])
            return lang, prob
        except Exception:
            return self.languages[0], 0.0

    def transcribe(self, audio: np.ndarray) -> Transcript:
        lang, prob = self._detect(audio)
        segments, _ = self.model.transcribe(audio, language=lang, beam_size=1,
                                            vad_filter=False, condition_on_previous_text=False)
        text = " ".join(s.text.strip() for s in segments).strip()
        return Transcript(text=text, lang=lang, lang_prob=prob)
