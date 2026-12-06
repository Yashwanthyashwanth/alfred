import json
from types import SimpleNamespace as NS

import cv2
import numpy as np

from alfred.display.client import DisplayClient
from alfred.memory import MemoryStore
from alfred.memory.facts import Facts
from alfred.vision.picker import Picker, contact_sheet


def test_facts_add_dedupe_forget_and_prompt(tmp_path):
    store = MemoryStore(tmp_path / "m.db", tmp_path)
    f = Facts(store)
    f.add("204554.jpg shows me and my father")
    f.add("204554.jpg shows me and my father")          # duplicate ignored
    f.add("My father's name is Ramesh", "fact")
    assert len(f.all()) == 2
    assert f.matching("show my father")[0]["text"].startswith(("204554", "My father"))
    block = f.prompt_block()
    assert block == ""                                     # facts are retrieved per turn, not listed
    assert f.forget("ramesh") == 1 and len(f.all()) == 1


def test_misheard_file_number_finds_closest(tmp_path):
    store = MemoryStore(tmp_path / "m.db", tmp_path)
    ev = tmp_path / "events" / "2026-12-05"
    ev.mkdir(parents=True)
    for n in ("204554", "204523", "210000"):
        (ev / f"{n}.jpg").write_bytes(b"x")
    d = DisplayClient(store, [tmp_path / "events"])
    assert d.find_file("2045554.jpg").name == "204554.jpg"     # extra digit heard
    assert d.find_file("99999.jpg") is None                     # nothing close


def _img(path, color):
    cv2.imwrite(str(path), np.full((180, 320, 3), color, np.uint8))


class FakeIndex:
    def __init__(self, paths):
        self.paths = paths

    def update(self, **k):
        return 0

    def search(self, q, k=24, within=None):
        return [{"path": str(p), "score": 1.0 - i * 0.01, "why": "looks similar"} for i, p in enumerate(self.paths)]


def test_picker_uses_one_vision_call_and_reports_uncertainty(tmp_path, monkeypatch):
    paths = []
    for i in range(6):
        p = tmp_path / f"{i}.jpg"
        _img(p, (i * 40, 80, 120))
        paths.append(p)
    sheet = contact_sheet(paths)
    assert cv2.imdecode(np.frombuffer(sheet, np.uint8), 1).shape[1] == 6 * 240
    calls = []

    class FakeModels:
        def generate_content(self, **kw):
            calls.append(kw)
            return NS(text=json.dumps({"best": [3, 5], "confident": False, "reason": "older man in both"}),
                      usage_metadata=None)
    pk = Picker(FakeIndex(paths))
    pk._client = NS(models=FakeModels())
    out = pk.pick("my father")
    assert len(calls) == 1
    assert [p.name for p in out["chosen"]] == ["2.jpg", "4.jpg"] and not out["confident"]
