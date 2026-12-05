import pytest

from alfred.live.wake import find_wake


@pytest.mark.parametrize("text,rest", [
    ("Alfred, play some music.", "play some music"),
    ("Hey Alfred", ""),
    ("alfred what time is it", "what time is it"),
    ("Al fred, turn the volume up", "turn the volume up"),
    ("ಆಲ್ಫ್ರೆಡ್ ಹಾಡು ಹಾಕು", "ಹಾಡು ಹಾಕು"),
])
def test_wake_word_found(text, rest):
    assert find_wake(text) == rest


@pytest.mark.parametrize("text", ["I'm going to the market", "Alfredo pasta is nice", "", "offered a deal"])
def test_wake_word_absent(text):
    assert find_wake(text) is None
