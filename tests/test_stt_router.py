import numpy as np

from alfred.speech.stt import WhisperSTT


class _Seg:
    def __init__(self, text):
        self.text = text


class _FakeModel:
    def __init__(self, name, en_prob=0.0):
        self.name = name
        self.en_prob = en_prob
        self.calls = []

    def detect_language(self, audio):
        rest = 1.0 - self.en_prob
        return "en", self.en_prob, [("en", self.en_prob), ("ta", rest), ("kn", 0.0)]

    def transcribe(self, audio, language, **kw):
        self.calls.append(language)
        return [_Seg(f"{self.name}:{language}")], None


class _FakeKannada:
    def transcribe(self, audio):
        return "kn:kn"


def _stt(en_prob, with_kannada=True):
    stt = WhisperSTT.__new__(WhisperSTT)
    stt.languages = ["kn", "en"]
    stt.english_min_prob = 0.6
    stt.model = _FakeModel("base", en_prob)
    stt.kannada = _FakeKannada() if with_kannada else None
    return stt


def test_confident_english_stays_on_base_model():
    tr = _stt(0.95).transcribe(np.zeros(16000, dtype=np.float32))
    assert tr.lang == "en" and tr.text == "base:en"


def test_unsure_speech_goes_to_kannada_model():
    tr = _stt(0.3).transcribe(np.zeros(16000, dtype=np.float32))
    assert tr.lang == "kn" and tr.text == "kn:kn"


def test_without_kannada_model_falls_back_to_detector():
    tr = _stt(0.3, with_kannada=False).transcribe(np.zeros(16000, dtype=np.float32))
    assert tr.lang == "en" and tr.text == "base:en"
