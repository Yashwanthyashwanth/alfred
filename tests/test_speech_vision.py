import numpy as np

from alfred.speech.mic import FRAME_SAMPLES, Segmenter
from alfred.speech.tts import sentences
from alfred.vision.camera import KeyframeGate


def test_sentences_stream():
    chunks = ["Good evening, sir. ", "Your tea is ", "ready. Shall I", " run the bath? Yes."]
    assert list(sentences(chunks)) == [
        "Good evening, sir.", "Your tea is ready.", "Shall I run the bath?", "Yes."]


def test_sentences_kannada_and_decimals():
    out = list(sentences(["ನಮಸ್ಕಾರ, ಹೇಗಿದ್ದೀರಿ ಸರ್? ", "Version 3.5 is out today. ok"]))
    assert out == ["ನಮಸ್ಕಾರ, ಹೇಗಿದ್ದೀರಿ ಸರ್?", "Version 3.5 is out today.", "ok"]


def test_segmenter_cuts_on_silence():
    speech = b"\x01" * (FRAME_SAMPLES * 2)
    silence = b"\x00" * (FRAME_SAMPLES * 2)
    seg = Segmenter(lambda f: f[0] == 1, silence_ms=300, min_speech_ms=150)
    frames = [silence] * 5 + [speech] * 20 + [silence] * 10
    outs = [u for i, f in enumerate(frames) if (u := seg.push(f, i * 0.03))]
    assert len(outs) == 1
    assert outs[0].audio.dtype == np.float32
    # a short click is ignored
    seg2 = Segmenter(lambda f: f[0] == 1, silence_ms=300, min_speech_ms=150)
    assert not [u for f in [speech] * 2 + [silence] * 12 if (u := seg2.push(f, 0))]


def test_keyframe_gate():
    g = KeyframeGate(threshold=0.08, max_gap_s=30)
    dark = np.zeros((720, 1280), dtype=np.uint8)
    bright = np.full((720, 1280), 200, dtype=np.uint8)
    assert g.should_keep(dark, 0)
    assert not g.should_keep(dark, 1)
    assert g.should_keep(bright, 2)
    assert not g.should_keep(bright, 20)
    assert g.should_keep(bright, 33)          # heartbeat while someone is present
    assert not g.should_keep(bright, 70, person_present=False)
