"""Online 3D props: search both sites, pick by number, safe downloads with credits. No network, no token."""

import hashlib
import io
import json
import zipfile

import httpx
import pytest

from alfred.interface.board import Board, call_interface_tool
from alfred.interface.models_online import OnlineModels, slug

GLB = b"glTF" + b"\0" * 64
POLYHAVEN_ASSETS = {
    "Barrel_01": {"name": "Barrel_01", "categories": ["industrial"], "tags": ["barrel", "oil", "drum"], "authors": {"Jorge Camacho": "All"},
                  "polycount": 2682, "download_count": 900},
    "WoodenChair_01": {"name": "Wooden Chair 01", "categories": ["furniture", "seating"], "tags": ["chair", "wood"],
                       "authors": {"Rob Tuytel": "All"}, "polycount": 4000, "download_count": 500},
    "SchoolChair_01": {"name": "School Chair 01", "categories": ["furniture"], "tags": ["chair"], "authors": {"A B": "All"},
                       "polycount": 3000, "download_count": 100},
}
SKETCHFAB_RESULTS = [
    {"uid": "f0e261d8bca74c59", "name": "Helmet V1", "faceCount": 6520, "license": {"label": "CC Attribution"},
     "user": {"displayName": "alienmonkei"}, "archives": {"glb": {"size": 32_100_000}}, "viewerUrl": "https://sketchfab.com/3d-models/h-f0e2"},
    {"uid": "bbbb0000cccc1111", "name": "Giant Helmet", "faceCount": 90000, "license": {"label": "CC Attribution"},
     "user": {"displayName": "big"}, "archives": {"glb": {"size": 400_000_000}}, "viewerUrl": "https://sketchfab.com/3d-models/g"},
]
BARREL_GLTF = b'{"asset":{"version":"2.0"}}'
BARREL_BIN = b"\1\2\3\4" * 10
TEXTURE = b"\xff\xd8jpegbytes"


def md5(b):
    return hashlib.md5(b).hexdigest()


def make_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


class Fake:
    """Answers like Sketchfab and Poly Haven, and records what was asked."""

    def __init__(self):
        self.requests = []
        self.sketchfab_download = {"glb": {"url": "https://files.example/helmet.glb"}}
        self.blobs = {"https://files.example/helmet.glb": GLB, "https://dl.polyhaven.org/Barrel_01.gltf": BARREL_GLTF,
                      "https://dl.polyhaven.org/Barrel_01.bin": BARREL_BIN, "https://dl.polyhaven.org/tex.jpg": TEXTURE}
        self.bad_md5 = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url.startswith("https://api.polyhaven.com/assets"):
            return httpx.Response(200, json=POLYHAVEN_ASSETS)
        if url.startswith("https://api.polyhaven.com/files/Barrel_01"):
            inc = {"Barrel_01.bin": {"url": "https://dl.polyhaven.org/Barrel_01.bin", "md5": md5(BARREL_BIN), "size": len(BARREL_BIN)},
                   "textures/tex.jpg": {"url": "https://dl.polyhaven.org/tex.jpg", "md5": "bad" if self.bad_md5 else md5(TEXTURE),
                                        "size": len(TEXTURE)}}
            entry = {"url": "https://dl.polyhaven.org/Barrel_01.gltf", "md5": md5(BARREL_GLTF), "size": len(BARREL_GLTF), "include": inc}
            return httpx.Response(200, json={"gltf": {"1k": {"gltf": entry}, "2k": {"gltf": entry}}})
        if url.startswith("https://api.sketchfab.com/v3/search"):
            return httpx.Response(200, json={"results": SKETCHFAB_RESULTS})
        if "/download" in url and "sketchfab.com/v3/models" in url:
            if request.headers.get("Authorization") != "Token secret-token":
                return httpx.Response(401, json={"detail": "no"})
            return httpx.Response(200, json=self.sketchfab_download)
        if url in self.blobs:
            return httpx.Response(200, content=self.blobs[url])
        return httpx.Response(404)


@pytest.fixture
def fake():
    return Fake()


@pytest.fixture
def online(tmp_path, fake):
    return OnlineModels(tmp_path / "props", max_mb=120, client=httpx.Client(transport=httpx.MockTransport(fake)))


def test_search_numbers_results_skips_oversized_and_asks_for_a_pick(online, monkeypatch):
    monkeypatch.delenv("SKETCHFAB_TOKEN", raising=False)
    out = online.search("a helmet")
    assert "1. Helmet V1 - 6,520 faces, 32 MB, CC Attribution, by alienmonkei (sketchfab)" in out
    assert "Giant Helmet" not in out                          # 400 MB is over the limit
    assert "SKETCHFAB_TOKEN" in out and "which number" in out
    assert [r.n for r in online.results] == [1]


def test_search_filters_sketchfab_and_prefers_free_cc0_polyhaven_first(online, fake):
    out = online.search("wooden chairs")
    assert online.results[0].source == "polyhaven" and "WoodenChair_01" == online.results[0].id and "CC0" in online.results[0].license
    sk = [r for r in fake.requests if "sketchfab.com/v3/search" in str(r.url)][0].url.params
    assert sk["downloadable"] == "true" and sk["max_face_count"] == "150000" and sk["q"] == "wooden chairs"
    assert [r.id for r in online.results] == ["WoodenChair_01", "f0e261d8bca74c59", "SchoolChair_01"]   # best chair, Sketchfab, next chair
    assert "Barrel_01" not in out                                                         # unrelated Poly Haven models are not offered
    assert [r.source for r in online.results if r.n == 1] == ["polyhaven"] and "ferrari" not in out


def test_polyhaven_download_verifies_checksums_and_writes_credit(online, tmp_path):
    online.search("barrel")
    rel, msg = online.download(1)
    assert rel == "downloads/polyhaven/Barrel_01/Barrel_01.gltf" and "CC0" in msg and "Jorge Camacho" in msg
    folder = tmp_path / "props" / "downloads" / "polyhaven" / "Barrel_01"
    assert (folder / "Barrel_01.gltf").read_bytes() == BARREL_GLTF and (folder / "textures" / "tex.jpg").read_bytes() == TEXTURE
    credit = json.loads((folder / "credit.json").read_text(encoding="utf-8"))
    assert credit["author"] == "Jorge Camacho" and credit["license"].startswith("CC0") and credit["url"] == "https://polyhaven.com/a/Barrel_01"
    assert "Barrel_01 by Jorge Camacho, CC0" in (tmp_path / "props" / "CREDITS.md").read_text(encoding="utf-8")


def test_a_corrupt_download_is_rejected_and_leaves_no_partial_file(online, fake, tmp_path):
    fake.bad_md5 = True
    online.search("barrel")
    rel, msg = online.download(1)
    assert rel == "" and "checksum mismatch" in msg
    assert not list((tmp_path / "props").rglob("*.part")) and not (tmp_path / "props" / "CREDITS.md").exists()


def test_sketchfab_needs_the_token_then_downloads_the_glb(online, monkeypatch, tmp_path):
    online.search("helmet")
    monkeypatch.delenv("SKETCHFAB_TOKEN", raising=False)
    rel, msg = online.download(1)
    assert rel == "" and "SKETCHFAB_TOKEN" in msg and ".env" in msg
    monkeypatch.setenv("SKETCHFAB_TOKEN", "wrong")
    assert online.download(1)[0] == "" and "refused" in online.download(1)[1]
    monkeypatch.setenv("SKETCHFAB_TOKEN", "secret-token")
    rel, msg = online.download(1)
    assert rel == "downloads/sketchfab/helmet-v1-f0e261d8/helmet-v1.glb" and (tmp_path / "props" / rel).read_bytes() == GLB
    assert "CC Attribution" in msg and "alienmonkei" in msg
    assert "secret-token" not in msg and "secret-token" not in (tmp_path / "props" / "CREDITS.md").read_text(encoding="utf-8")


def test_sketchfab_gltf_zip_is_unpacked_safely(online, fake, monkeypatch, tmp_path):
    monkeypatch.setenv("SKETCHFAB_TOKEN", "secret-token")
    fake.sketchfab_download = {"gltf": {"url": "https://files.example/m.zip"}}
    fake.blobs["https://files.example/m.zip"] = make_zip({"scene.gltf": b"{}", "scene.bin": b"1234", "textures/a.png": b"png",
                                                          "evil.exe": b"MZ"})
    online.search("helmet")
    rel, _ = online.download(1)
    assert rel.endswith("/scene.gltf") and (tmp_path / "props" / rel).exists()
    assert not list((tmp_path / "props").rglob("evil.exe")) and not list((tmp_path / "props").rglob("*.zip"))
    fake.blobs["https://files.example/m.zip"] = make_zip({"../../escape.gltf": b"{}"})
    online.search("helmet")
    rel, msg = online.download(1)
    assert rel == "" and "unsafe" in msg and not (tmp_path / "escape.gltf").exists()


def test_size_limit_and_plain_http_are_refused(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("SKETCHFAB_TOKEN", "secret-token")
    small = OnlineModels(tmp_path / "props", max_mb=0.00001, client=httpx.Client(transport=httpx.MockTransport(fake)))
    small.results = []
    small.search("barrel")
    rel, msg = small.download(1)
    assert rel == "" and "limit" in msg
    ok = OnlineModels(tmp_path / "p2", client=httpx.Client(transport=httpx.MockTransport(fake)))
    ok.search("helmet")
    fake.sketchfab_download = {"glb": {"url": "http://files.example/helmet.glb"}}
    assert ok.download(1)[0] == "" and "non-https" in ok.download(1)[1]


def test_unknown_number_before_a_search(online):
    assert "search first" in online.download(3)[1]
    assert slug("Ferrari F40 (Black)!") == "ferrari-f40-black"


def _board(tmp_path, fake):
    (tmp_path / "barehands").mkdir(exist_ok=True)
    (tmp_path / "barehands" / "server.py").write_text("#", encoding="utf-8")
    return Board(tmp_path, tmp_path / "props", http=httpx.Client(transport=httpx.MockTransport(fake)))


def test_alfred_asks_before_searching_online(tmp_path, fake):
    b = _board(tmp_path, fake)
    out = b.search_models("earth globe")
    assert "ask the user first" in out and "agreed=true" in out
    assert not fake.requests                                   # nothing left the laptop
    assert "Barrel_01" in b.search_models("barrel", agreed=True)


def test_results_become_cards_with_a_none_option(tmp_path, fake, monkeypatch):
    b = _board(tmp_path, fake)
    cmds = []
    monkeypatch.setattr(b, "_post", lambda cmd: cmds.append(cmd) or True)
    out = b.search_models("barrel", agreed=True)
    assert "Barrel_01" in out and cmds == []                   # board closed: text only
    b.is_open = True
    out = b.search_models("barrel", agreed=True)
    cards = [c for c in cmds if c["a"] == "add_card"]
    assert cards[0]["title"] == "1. Barrel_01" and "CC0" in cards[0]["body"]
    assert cards[-1]["title"] == "None of these" and "tap" in cards[-1]["body"].lower()
    assert "tap one" in out and "say none" in out
    # a new search sends the previous search's cards away first
    assert [c["title"] for c in cmds if c["a"] == "yank"] == ["1. Barrel_01", "2. Helmet V1", "None of these"]


def test_a_new_search_and_a_download_clear_the_old_option_cards(tmp_path, fake, monkeypatch):
    b = _board(tmp_path, fake)
    cmds = []
    monkeypatch.setattr(b, "_post", lambda cmd: cmds.append(cmd) or True)
    b.is_open = True
    b.search_models("barrel", agreed=True)
    del cmds[:]
    monkeypatch.setattr(b, "props", lambda: ["downloads/polyhaven/Barrel_01/Barrel_01.gltf"])
    msg = b.download_model(1)
    assert "Downloaded Barrel_01" in msg
    assert [c["title"] for c in cmds if c["a"] == "yank"] == ["1. Barrel_01", "2. Helmet V1", "None of these"]      # cards sent away
    assert cmds[-1] == {"a": "hand", "src": "downloads/polyhaven/Barrel_01/Barrel_01.gltf"}
    b.search_models("barrel", agreed=True)
    del cmds[:]
    assert b.download_model(0) == "Dismissed the options; nothing was downloaded."          # "none of these", by voice
    assert [c["a"] for c in cmds] == ["yank", "yank", "yank"] and b.online.results == []        # both options and the none card


def test_a_card_picked_on_the_board_is_downloaded_and_live_is_told(tmp_path, fake, monkeypatch):
    b = _board(tmp_path, fake)
    notices, cmds = [], []
    b.on_notice = notices.append
    monkeypatch.setattr(b, "_post", lambda cmd: cmds.append(cmd) or True)
    monkeypatch.setattr(b, "props", lambda: ["downloads/polyhaven/Barrel_01/Barrel_01.gltf"])
    b.is_open = True
    b.search_models("barrel", agreed=True)
    b._on_pick(1)
    assert "tapped option 1 (Barrel_01)" in notices[0] and "Downloaded Barrel_01" in notices[1]
    assert (tmp_path / "props" / "downloads" / "polyhaven" / "Barrel_01" / "Barrel_01.gltf").is_file()
    b._on_pick(0)
    assert "none of the options" in notices[-1] and b.online.results == []


def test_the_pick_watcher_ignores_old_picks_and_reacts_to_new_ones(tmp_path, fake, monkeypatch):
    import threading
    import time as _time

    from alfred.interface import board as board_mod
    b = _board(tmp_path, fake)
    picked = []
    monkeypatch.setattr(b, "_on_pick", picked.append)
    states = iter([{"picked": {"n": 2, "id": 100}}, {"picked": {"n": 2, "id": 100}}, {"picked": None}, {"picked": {"n": 3, "id": 250}},
                   {"picked": {"n": 3, "id": 250}}])
    last = {}

    class R:
        def __init__(self, d):
            self.d = d

        def json(self):
            return self.d

    def fake_get(url, timeout=0):
        last.update(next(states, last))
        return R(dict(last))
    monkeypatch.setattr(board_mod.httpx, "get", fake_get)
    monkeypatch.setattr(b._stop, "wait", lambda t: _time.sleep(0.01) or False)
    th = threading.Thread(target=b._watch_picks, daemon=True)
    th.start()
    _time.sleep(0.4)
    b._stop.wait = lambda t: True
    th.join(2)
    assert picked == [3]                                       # the pick that was already there when the board opened is old news


def test_tool_dispatch_reaches_the_new_tools(tmp_path, fake):
    b = _board(tmp_path, fake)
    assert "ask the user first" in call_interface_tool(b, "search_models", {"query": "barrel"})
    assert "Barrel_01" in call_interface_tool(b, "search_models", {"query": "barrel", "agreed": True})
    assert "Downloaded Barrel_01" in call_interface_tool(b, "download_model", {"number": 1})
    assert "isn't available" in call_interface_tool(None, "search_models", {"query": "x"})
