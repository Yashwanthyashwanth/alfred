"""Text to speech: Kokoro (English, CPU/ONNX) and Indic Parler-TTS (Kannada, GPU)."""

from __future__ import annotations

import re
from typing import Iterable, Iterator, Protocol

import numpy as np

from ..brain import is_kannada


class Voice(Protocol):
    def synth(self, text: str) -> tuple[np.ndarray, int]: ...


class KokoroVoice:
    def __init__(self, model_path: str, voices_path: str, voice: str = "bm_george"):
        from kokoro_onnx import Kokoro
        self.k = Kokoro(model_path, voices_path)
        self.voice = voice

    def synth(self, text: str) -> tuple[np.ndarray, int]:
        samples, sr = self.k.create(text, voice=self.voice, speed=1.0, lang="en-gb")
        return np.asarray(samples, dtype=np.float32), sr


class IndicParlerVoice:
    """Loaded lazily on first Kannada reply (~2 GB VRAM), per the GPU slot plan."""

    REPO = "ai4bharat/indic-parler-tts"

    def __init__(self, speaker: str = "Suresh", device: str | None = None):
        self.speaker = speaker
        self.device = device
        self._loaded = False

    def _load(self) -> None:
        import torch
        from parler_tts import ParlerTTSForConditionalGeneration
        from transformers import AutoTokenizer
        self.torch = torch
        self.device = self.device or ("cuda" if torch.cuda.is_available() else "cpu")
        self.model = ParlerTTSForConditionalGeneration.from_pretrained(self.REPO).to(self.device)
        self.tok = AutoTokenizer.from_pretrained(self.REPO)
        self.desc_tok = AutoTokenizer.from_pretrained(self.model.config.text_encoder._name_or_path)
        self._loaded = True

    def synth(self, text: str) -> tuple[np.ndarray, int]:
        if not self._loaded:
            self._load()
        desc = (f"{self.speaker} speaks in a calm, warm, moderately paced voice with very clear "
                f"audio and no background noise.")
        d = self.desc_tok(desc, return_tensors="pt").to(self.device)
        p = self.tok(text, return_tensors="pt").to(self.device)
        with self.torch.inference_mode():
            gen = self.model.generate(input_ids=d.input_ids, attention_mask=d.attention_mask,
                                      prompt_input_ids=p.input_ids,
                                      prompt_attention_mask=p.attention_mask)
        return gen.cpu().numpy().squeeze().astype(np.float32), self.model.config.sampling_rate


_SENTENCE_END = re.compile(r"[.!?।]+(?=\s)")


def sentences(chunks: Iterable[str], min_chars: int = 12) -> Iterator[str]:
    """Group streamed text into sentences so speech can start before the reply ends.

    A sentence ends at . ! ? or the danda, followed by whitespace; very short sentences
    are merged with the next one so TTS isn't called for "Yes."
    """
    buf = ""
    for chunk in chunks:
        buf += chunk
        start = 0
        for m in _SENTENCE_END.finditer(buf):
            if m.end() - start >= min_chars:
                yield buf[start:m.end()].strip()
                start = m.end()
        buf = buf[start:]
    if buf.strip():
        yield buf.strip()


class Speaker:
    """Routes each sentence to the right voice by script and plays it."""

    def __init__(self, english: Voice | None, kannada: Voice | None, output_device=None):
        self.english = english
        self.kannada = kannada
        self.output_device = output_device if output_device not in ("", None) else None

    def say(self, text: str) -> None:
        voice = self.kannada if is_kannada(text) else self.english
        if voice is None:
            return
        try:
            audio, sr = voice.synth(text)
        except Exception as e:
            print(f"  [tts error: {e}]")
            return
        import sounddevice as sd
        sd.play(audio, sr, device=self.output_device)
        sd.wait()


def build_speaker(cfg) -> Speaker:
    english = kannada = None
    if cfg.get("tts.english") == "kokoro":
        model = cfg.path("tts.kokoro_model", "models/kokoro-v1.0.onnx")
        voices = cfg.path("tts.kokoro_voices", "models/voices-v1.0.bin")
        if model.exists() and voices.exists():
            english = KokoroVoice(str(model), str(voices), cfg.get("tts.kokoro_voice", "bm_george"))
        else:
            print(f"  [Kokoro model files not found in {model.parent}; English replies are text only]")
    if cfg.get("tts.kannada") == "indic-parler":
        try:
            import parler_tts  # noqa: F401
            kannada = IndicParlerVoice(cfg.get("tts.kannada_speaker", "Suresh"))
        except ImportError:
            print("  [parler-tts not installed; Kannada replies are text only. See README.]")
    return Speaker(english, kannada, cfg.get("voice.output_device"))
