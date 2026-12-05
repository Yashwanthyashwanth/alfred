import time

from alfred.assistant import Alfred


def run(alfred, text):
    return "".join(alfred.respond(text).reply)


def test_conversation_is_logged_and_recalled(cfg):
    a = Alfred(cfg)
    run(a, "remember that my passport is in the blue drawer")
    reply = run(a, "where is my passport?")
    assert "I found" in reply  # echo brain reports memory items it was given
    speakers = [r["speaker"] for r in a.store.recent_utterances(10)]
    assert speakers == ["me", "alfred", "me", "alfred"]


def test_brain_switch_is_a_local_command(cfg):
    a = Alfred(cfg)
    turn = a.respond("Alfred, use openai")
    msg = "".join(turn.reply)
    assert turn.is_command
    # no key in the test env, so the switch is refused and the active brain stays
    assert a.brains.active == "echo" or "Now using" in msg


def test_forget_command(cfg):
    a = Alfred(cfg)
    a.store.add_utterance("something private", "me", time.time() - 60)
    reply = run(a, "Alfred, forget the last 5 minutes")
    assert "erased" in reply
    assert a.store.stats()["utterance"] == 0


def test_pause_stops_logging(cfg):
    a = Alfred(cfg)
    run(a, "pause recording")
    before = a.store.stats()["utterance"]
    run(a, "this should not be stored")
    assert a.store.stats()["utterance"] == before
    run(a, "resume recording")
    assert not a.paused
