import time

import numpy as np

from alfred.memory import MemoryStore, Retriever
from alfred.memory.facts import Facts
from alfred.memory.semantic import SemanticIndex

VOCAB = ["frog", "funny", "hilarious", "father", "photo", "picture", "music", "video", "passport", "drawer"]


class BagEmbedder:
    """Deterministic toy embedder: shared concepts -> similar vectors ('funny' ~ 'hilarious')."""
    SYN = {"hilarious": "funny", "picture": "photo", "amphibian": "frog"}

    def __init__(self, name, fail=False):
        self.name = name
        self.fail = fail
        self.calls = 0

    def embed(self, texts, query=False):
        self.calls += 1
        if self.fail:
            raise ConnectionError("offline")
        out = []
        for t in texts:
            v = np.zeros(len(VOCAB), np.float32)
            import re
            for w in re.findall(r"[a-z]+", t.lower()):
                w = self.SYN.get(w, w)
                if w in VOCAB:
                    v[VOCAB.index(w)] += 1
            out.append(v / (np.linalg.norm(v) or 1))
        return np.stack(out)


def _store(tmp_path):
    store = MemoryStore(tmp_path / "m.db", tmp_path)
    Facts(store)
    return store


def test_vectors_are_tagged_per_model_and_never_mixed(tmp_path):
    store = _store(tmp_path)
    store.add_utterance("me: show me a funny frog photo", "me")
    idx = SemanticIndex(store, BagEmbedder("g@10"), BagEmbedder("local@10"))
    assert idx.step() == {"g@10": 1, "local@10": 1}
    models = {r[0] for r in store.conn.execute("SELECT DISTINCT model FROM vec")}
    assert models == {"g@10", "local@10"}
    assert len(idx.search("frog")) == 2            # one ranking per model, fused later


def test_offline_local_now_gemini_catches_up_later(tmp_path):
    store = _store(tmp_path)
    store.add_utterance("me: where is my passport", "me")
    g = BagEmbedder("g@10", fail=True)
    idx = SemanticIndex(store, g, BagEmbedder("local@10"))
    assert idx.step() == {"local@10": 1}             # Gemini down: local covers it
    assert idx.stats()["models"]["g@10"]["missing"] == 1
    g.fail = False
    idx.offline_until = 0                            # back online
    assert idx.step() == {"g@10": 1}                 # catches up, nothing lost


def test_drop_and_reembed_one_model_keeps_text(tmp_path):
    store = _store(tmp_path)
    store.add_utterance("me: play some music", "me")
    idx = SemanticIndex(store, BagEmbedder("g@10"), BagEmbedder("local@10"))
    idx.step()
    assert idx.drop("local@10") == 1
    assert store.stats()["utterance"] == 1           # the memory itself is untouched
    assert idx.step() == {"local@10": 1}             # rebuilt from the text


def test_months_old_action_recalled_by_meaning(tmp_path):
    store = _store(tmp_path)
    long_ago = time.time() - 90 * 86400
    store.add_action("show_photos", "show_photos(query=crazy frog) -> Showing frog_lol.jpg", ts=long_ago)
    for i in range(30):                               # lots of newer, unrelated memories
        store.add_utterance(f"me: tell me about the music video {i}", "me")
    idx = SemanticIndex(store, BagEmbedder("g@10"), BagEmbedder("local@10"))
    while idx.step():
        pass
    r = Retriever(store, semantic=idx)
    top = r.search("do you remember the hilarious amphibian picture you showed me", top_k=3)
    assert top and top[0].kind == "action" and "frog_lol.jpg" in top[0].text
