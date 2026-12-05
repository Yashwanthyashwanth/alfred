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


KANNADA_HF_MODEL = "BuzzASR/kannada"   # Whisper large-v3 fine-tuned on Kannada (MIT)


def download_kannada_model(hf_model: str = KANNADA_HF_MODEL) -> str:
    """Fetch the Kannada model into the Hugging Face cache (one time, ~3 GB)."""
    from huggingface_hub import snapshot_download
    return snapshot_download(hf_model, allow_patterns=["*.json", "*.txt", "*.safetensors"])


class KannadaWhisper:
    """BuzzASR/kannada through transformers.

    It ships its own Kannada tokenizer (special tokens start at 51865, not 50257), which
    faster-whisper's converter mangles, so it runs in PyTorch instead. Needs the `kannada`
    extra (torch + transformers).
    """

    def __init__(self, hf_model: str = KANNADA_HF_MODEL, device: str = "cuda"):
        import torch
        from transformers import WhisperForConditionalGeneration, WhisperProcessor
        self.torch = torch
        self.device = device if (device == "cpu" or torch.cuda.is_available()) else "cpu"
        self.dtype = torch.float16 if self.device == "cuda" else torch.float32
        self.proc = WhisperProcessor.from_pretrained(hf_model)
        self.model = WhisperForConditionalGeneration.from_pretrained(
            hf_model, torch_dtype=self.dtype).to(self.device).eval()
        g = self.model.generation_config  # outdated config: drive the prompt by hand
        g.suppress_tokens = None
        g.begin_suppress_tokens = None
        g.forced_decoder_ids = None
        tk = self.proc.tokenizer
        self.prompt = [tk.convert_tokens_to_ids(t) for t in
                       ("<|startoftranscript|>", "<|kn|>", "<|transcribe|>", "<|notimestamps|>")]
        self.transcribe(np.zeros(16000, dtype=np.float32))  # warm up CUDA (first call ~15 s)

    def transcribe(self, audio: np.ndarray) -> str:
        torch = self.torch
        feats = self.proc(audio, sampling_rate=16000, return_tensors="pt").input_features
        feats = feats.to(self.device, self.dtype)
        dec = torch.tensor([self.prompt], device=self.device)
        max_new = min(200, 20 + int(len(audio) / 16000 * 12))  # ~12 tokens per second of speech
        with torch.no_grad():
            ids = self.model.generate(feats, decoder_input_ids=dec, num_beams=5,
                                      max_new_tokens=max_new, no_repeat_ngram_size=4,
                                      repetition_penalty=1.2)
        return self.proc.tokenizer.decode(ids[0][len(self.prompt):], skip_special_tokens=True).strip()


class WhisperSTT:
    """Whisper for English, plus an optional Kannada-trained Whisper for everything else.

    Stock Whisper barely knows Kannada: its language detector gives Kannada ~0% on real
    Kannada speech and then writes invented English. So the router trusts the detector only
    for English: when it is at least `english_min_prob` sure the clip is English, the base
    model transcribes it; otherwise the Kannada model does.
    """

    def __init__(self, model: str = "large-v3-turbo", device: str = "auto",
                 compute_type: str = "auto", languages: list[str] | None = None,
                 kannada_model: str | None = None, english_min_prob: float = 0.6):
        from faster_whisper import WhisperModel
        self.languages = languages or ["kn", "en"]
        self.english_min_prob = english_min_prob
        self.kannada = None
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
        if kannada_model and "kn" in self.languages:
            self.kannada = KannadaWhisper(kannada_model, device=self.device)

    def _detect(self, audio: np.ndarray) -> tuple[str, float]:
        try:
            lang, prob, all_probs = self.model.detect_language(audio[: 16000 * 3])
            probs = dict(all_probs)
            if self.kannada is not None:
                en = probs.get("en", 0.0)
                return ("en", en) if en >= self.english_min_prob else ("kn", 1.0 - en)
            allowed = [(l, p) for l, p in all_probs if l in self.languages]
            if allowed:
                return max(allowed, key=lambda x: x[1])
            return lang, prob
        except Exception:
            return self.languages[0], 0.0

    def transcribe(self, audio: np.ndarray) -> Transcript:
        lang, prob = self._detect(audio)
        if lang == "kn" and self.kannada is not None:
            return Transcript(text=self.kannada.transcribe(audio), lang=lang, lang_prob=prob)
        segments, _ = self.model.transcribe(audio, language=lang, beam_size=1,
                                            vad_filter=False, condition_on_previous_text=False)
        text = " ".join(s.text.strip() for s in segments).strip()
        return Transcript(text=text, lang=lang, lang_prob=prob)
