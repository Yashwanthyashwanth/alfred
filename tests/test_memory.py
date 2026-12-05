from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from alfred.memory import Retriever, format_evidence, parse_time_range, plan, rrf
from alfred.memory.store import Evidence

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 5, 14, 0, tzinfo=IST)  # a Saturday


def ts(days_ago=0, hour=10, minute=0):
    d = (NOW - timedelta(days=days_ago)).replace(hour=hour, minute=minute)
    return d.timestamp()


def day_bounds(days_ago):
    d = (NOW - timedelta(days=days_ago)).replace(hour=0, minute=0, second=0, microsecond=0)
    return d.timestamp(), (d + timedelta(days=1)).timestamp()


def test_time_phrases():
    assert parse_time_range("what did I wear 5 days ago", NOW) == day_bounds(5)
    assert parse_time_range("five days ago", NOW) == day_bounds(5)
    assert parse_time_range("yesterday", NOW) == day_bounds(1)
    assert parse_time_range("ನಿನ್ನೆ ಏನು ಕುಡಿದೆ", NOW) == day_bounds(1)
    assert parse_time_range("೩ ದಿನಗಳ ಹಿಂದೆ", NOW) == day_bounds(3)
    assert parse_time_range("day before yesterday", NOW) == day_bounds(2)
    assert parse_time_range("today", NOW) == day_bounds(0)
    assert parse_time_range("last tuesday", NOW) == day_bounds(4)
    assert parse_time_range("where is my passport", NOW) == (None, None)
    t0, t1 = parse_time_range("yesterday morning", NOW)
    assert t0 == day_bounds(1)[0] + 5 * 3600 and t1 == day_bounds(1)[0] + 12 * 3600
    t0, t1 = parse_time_range("last 30 minutes", NOW)
    assert t1 - t0 == 1800


def test_plan_slots():
    p = plan("what was I wearing 5 days ago?", NOW)
    assert p.slots == ["clothing"] and p.visual and p.has_time
    assert "drink" in plan("what was I drinking while we talked about the trip", NOW).slots


def test_bm25_respects_time_filter(store):
    store.add_utterance("we should plan the Goa trip in January", "me", ts(5, 11))
    store.add_utterance("the Goa trip is cancelled", "me", ts(1, 11))
    hits = store.search_text("Goa trip", *day_bounds(5))
    assert len(hits) == 1 and "January" in hits[0].text


def test_kannada_search(store):
    store.add_utterance("ನಾನು ನಿನ್ನೆ ಕಾಫಿ ಕುಡಿದೆ", "me", ts(1))
    assert store.search_text("ಕಾಫಿ")


def test_wearing_five_days_ago(store):
    f1 = store.add_frame("frames/a.jpg", ts(5, 9, 12))
    store.set_caption(f1, "a man at a desk in a navy hoodie", True,
                      {"clothing.top": "navy hoodie", "drink": "black coffee", "holding": "none"})
    f2 = store.add_frame("frames/b.jpg", ts(5, 18, 40))
    store.set_caption(f2, "a man typing", True, {"clothing.top": "navy hoodie"})
    f3 = store.add_frame("frames/c.jpg", ts(2, 10))
    store.set_caption(f3, "a man in a red t-shirt", True, {"clothing.top": "red t-shirt"})

    hits = Retriever(store).search("What was I wearing 5 days ago?", now=NOW)
    assert hits[0].kind == "observation"
    assert "navy hoodie" in hits[0].text and "2 frames" in hits[0].text
    assert not any("red t-shirt" in h.text for h in hits)
    assert not any("none" in h.text.split("= ")[-1] for h in hits if h.kind == "observation")


def test_temporal_join(store):
    store.add_utterance("let's talk about the trip to Mysore", "me", ts(5, 15, 0))
    f = store.add_frame("frames/x.jpg", ts(5, 15, 1))
    store.set_caption(f, "man at desk with a mug", True, {"drink": "green tea"})
    hits = Retriever(store).search("what was I drinking when we talked about the trip 5 days ago",
                                   now=NOW)
    assert any("green tea" in h.text for h in hits)


def test_forget_deletes_rows_and_files(store, tmp_path):
    img = tmp_path / "data" / "frames" / "f.jpg"
    img.parent.mkdir(parents=True)
    img.write_bytes(b"x")
    store.add_utterance("old", "me", ts(1))
    store.add_utterance("secret", "me", ts(0, 13, 55))
    store.add_frame("frames/f.jpg", ts(0, 13, 56))
    counts = store.forget_since(ts(0, 13, 50))
    assert counts == {"observations": 0, "utterances": 1, "frames": 1, "files": 1}
    assert not img.exists()
    assert not store.search_text("secret")
    assert store.search_text("old")


def test_embeddings_roundtrip(store):
    import numpy as np

    class FakeEmbedder:
        def embed(self, texts, query=False):
            return np.array([[1.0, 0.0, 0.5] if "coffee" in t else [0.0, 1.0, 0.0]
                             for t in texts], dtype=np.float32)

    r = Retriever(store, FakeEmbedder())
    a = store.add_utterance("I love espresso coffee", "me", ts(3))
    b = store.add_utterance("the meeting ran long", "me", ts(3))
    r.index("utterance", a, ts(3), "I love espresso coffee")
    r.index("utterance", b, ts(3), "the meeting ran long")
    hits = r._dense(plan("coffee", NOW))
    assert hits[0].id == a


def test_rrf_and_format():
    a, b, c = (Evidence("utterance", i, 0.0, t) for i, t in enumerate("abc"))
    fused = rrf([[a, b], [b, c]])
    assert fused[0].id == b.id
    assert format_evidence(fused).startswith("MEMORY")


def test_episodes(store):
    store.add_utterance("one", "me", ts(0, 10, 0))
    store.add_utterance("two", "me", ts(0, 10, 3))
    store.add_utterance("three", "me", ts(0, 11, 0))
    assert store.stats()["episode"] == 2
