"""Online 3D props: search both sites, pick by number, safe downloads with credits. No network, no token."""

import hashlib
import io
import json
import zipfile
from types import SimpleNamespace

import httpx
import pytest

from alfred.interface import board as board_mod
from alfred.interface.board import Board, call_interface_tool
from alfred.interface.models_online import OnlineModels, slug

GLB = b"glTF" + b"\0" * 64
POLYHAVEN_ASSETS = {
    "Barrel_01": {"name": "Barrel_01", "categories": ["industrial"], "tags": ["barrel", "oil", "drum"], "authors": {"Jorge Camacho": "All"},
                  "polycount": 2682, "download_count": 900, "thumbnail_url": "https://cdn.polyhaven.com/asset_img/thumbs/Barrel_01.png?width=256"},
    "WoodenChair_01": {"name": "Wooden Chair 01", "categories": ["furniture", "seating"], "tags": ["chair", "wood"],
                       "authors": {"Rob Tuytel": "All"}, "polycount": 4000, "download_count": 500},
    "SchoolChair_01": {"name": "School Chair 01", "categories": ["furniture"], "tags": ["chair"], "authors": {"A B": "All"},
                       "polycount": 3000, "download_count": 100},
}
SKETCHFAB_RESULTS = [
    {"uid": "f0e261d8bca74c59", "name": "Helmet V1", "faceCount": 6520, "license": {"label": "CC Attribution"},
     "user": {"displayName": "alienmonkei"}, "archives": {"glb": {"size": 32_100_000}}, "viewerUrl": "https://sketchfab.com/3d-models/h-f0e2",
     "thumbnails": {"images": [{"url": "https://media.sketchfab.com/t64.jpeg", "width": 64},
                               {"url": "https://media.sketchfab.com/t256.jpeg", "width": 256},
                               {"url": "https://media.sketchfab.com/t720.jpeg", "width": 720}]}},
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
                      "https://dl.polyhaven.org/Barrel_01.bin": BARREL_BIN, "https://dl.polyhaven.org/tex.jpg": TEXTURE,
                      "https://media.sketchfab.com/t256.jpeg": b"\xff\xd8jpegthumb",
                      "https://cdn.polyhaven.com/asset_img/thumbs/Barrel_01.png?width=256": b"\x89PNGthumb"}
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
            kind = "image/jpeg" if url.endswith(".jpeg") else "image/png" if url.split("?")[0].endswith(".png") else "application/octet-stream"
            return httpx.Response(200, content=self.blobs[url], headers={"content-type": kind})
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


def page(monkeypatch, b):
    """Stands in for the board page: remembers every command, and its /state lists the cards that were added and not yet yanked."""
    sent = []

    def post(cmd):
        sent.append(cmd)
        return True

    def get(url, timeout=0):
        gone = {c["title"] for c in sent if c["a"] == "yank"}
        cards = [{"type": "card", "title": c["title"]} for c in sent if c["a"] == "add_card" and c["title"] not in gone]
        return SimpleNamespace(json=lambda: {"items": [{"type": "model", "title": "rocket"}] + cards})
    monkeypatch.setattr(b, "_post", post)
    monkeypatch.setattr(board_mod.httpx, "get", get)
    return sent


def test_alfred_asks_before_searching_online(tmp_path, fake):
    b = _board(tmp_path, fake)
    out = b.search_models("earth globe")
    assert "ask the user first" in out and "agreed=true" in out
    assert not fake.requests                                   # nothing left the laptop
    assert "Barrel_01" in b.search_models("barrel", agreed=True)


def test_results_become_cards_with_previews_and_a_none_option(tmp_path, fake, monkeypatch):
    b = _board(tmp_path, fake)
    sent = page(monkeypatch, b)
    assert "Barrel_01" in b.search_models("barrel", agreed=True) and sent == []        # board closed: text only, nothing fetched
    b.is_open = True
    out = b.search_models("barrel", agreed=True)
    cards = [c for c in sent if c["a"] == "add_card"]
    assert cards[0]["title"] == "1. Barrel_01" and "CC0" in cards[0]["body"]
    assert cards[0]["body"].startswith("{{img:/media/.options/") and cards[0]["body"].split("}} ")[0].endswith(("-1.png",))
    assert cards[1]["title"] == "2. Helmet V1" and cards[1]["body"].startswith("{{img:/media/.options/") and "-2.jpg" in cards[1]["body"]
    assert cards[-1]["title"] == "None of these" and "tap" in cards[-1]["body"].lower() and "{{img" not in cards[-1]["body"]
    assert "tap one" in out and "say none" in out
    shown = sorted(p.name for p in (tmp_path / "props" / ".options").iterdir())
    assert len(shown) == 2 and shown[0].endswith("-1.png") and shown[1].endswith("-2.jpg")      # the previews, saved locally
    # the smallest thumbnail that is at least 200 px wide was the one fetched
    assert any("t256.jpeg" in str(r.url) for r in fake.requests) and not any("t720" in str(r.url) for r in fake.requests)


def test_a_missing_preview_just_leaves_the_card_without_a_picture(tmp_path, fake, monkeypatch):
    del fake.blobs["https://media.sketchfab.com/t256.jpeg"]
    b = _board(tmp_path, fake)
    sent = page(monkeypatch, b)
    b.is_open = True
    b.search_models("barrel", agreed=True)
    cards = {c["title"]: c["body"] for c in sent if c["a"] == "add_card"}
    assert "{{img" in cards["1. Barrel_01"] and "{{img" not in cards["2. Helmet V1"]


def test_options_are_cleared_after_a_pick_and_only_cards_that_exist_are_touched(tmp_path, fake, monkeypatch):
    b = _board(tmp_path, fake)
    sent = page(monkeypatch, b)
    b.is_open = True
    monkeypatch.setattr(b, "props", lambda: ["downloads/polyhaven/Barrel_01/Barrel_01.gltf"])
    b.search_models("barrel", agreed=True)
    assert [c for c in sent if c["a"] == "yank"] == []                  # first search: no old options, so nothing to clear
    n = len(sent)
    msg = b.download_model(1)
    assert "Downloaded Barrel_01" in msg
    assert [c["title"] for c in sent[n:] if c["a"] == "yank"] == ["1. Barrel_01", "2. Helmet V1", "None of these"]
    assert sent[-1] == {"a": "hand", "src": "downloads/polyhaven/Barrel_01/Barrel_01.gltf"}


def test_clearing_never_sends_a_command_for_a_card_that_is_not_on_the_board(tmp_path, fake, monkeypatch):
    """The board treats a title it cannot find as 'the last item' and rips that away: your own prop."""
    b = _board(tmp_path, fake)
    sent = page(monkeypatch, b)
    b.is_open = True
    b.online.results = []
    b._dismiss_options()                                                # nothing shown yet
    b.search_models("barrel", agreed=True)
    b.search_models("barrel", agreed=True)                              # a second search clears the first set (they exist)
    yanks = [c["title"] for c in sent if c["a"] == "yank"]
    assert yanks == ["1. Barrel_01", "2. Helmet V1", "None of these"]
    sent.clear()
    only_the_rocket = SimpleNamespace(json=lambda: {"items": [{"type": "model", "title": "rocket"}]})
    monkeypatch.setattr(board_mod.httpx, "get", lambda url, timeout=0: only_the_rocket)
    b._dismiss_options()
    assert sent == []                                                   # the rocket is the only item: no yank at all
    monkeypatch.setattr(board_mod.httpx, "get", lambda url, timeout=0: (_ for _ in ()).throw(httpx.ConnectError("down")))
    b._dismiss_options()
    assert sent == []                                                   # board not answering: do nothing rather than guess


def test_none_of_these_by_voice_hides_the_options_but_remembers_them(tmp_path, fake, monkeypatch):
    b = _board(tmp_path, fake)
    sent = page(monkeypatch, b)
    b.is_open = True
    b.search_models("barrel", agreed=True)
    n = len(sent)
    assert b.download_model(0).startswith("Hid the options; nothing was downloaded.")
    assert [c["a"] for c in sent[n:]] == ["yank", "yank", "yank"]
    assert len(b.online.results) == 2                                     # still remembered: "show them again" works


def test_a_card_picked_on_the_board_is_downloaded_and_live_is_told(tmp_path, fake, monkeypatch):
    b = _board(tmp_path, fake)
    notices = []
    b.on_notice = notices.append
    sent = page(monkeypatch, b)
    monkeypatch.setattr(b, "props", lambda: ["downloads/polyhaven/Barrel_01/Barrel_01.gltf"])
    b.is_open = True
    b.search_models("barrel", agreed=True)
    b._on_pick(1)
    assert "tapped option 1 (Barrel_01)" in notices[0] and "Downloaded Barrel_01" in notices[1]
    assert (tmp_path / "props" / "downloads" / "polyhaven" / "Barrel_01" / "Barrel_01.gltf").is_file()
    assert any(c["a"] == "yank" and c["title"] == "1. Barrel_01" for c in sent)
    b._on_pick(0)
    assert "none of the options" in notices[-1] and len(b.online.results) == 2          # remembered, so they can be shown again


def test_the_page_script_keeps_leaving_cards_leaving_and_never_falls_back_to_another_item():
    from alfred.interface.board import brand_page
    html = ("<!DOCTYPE html>\n<html>\nfunction findItem(title) {\n  if (title) {\n    const f = 1;\n    if (f) return f;\n  }\n"
            "  return items.find(i => i.grabbedBy.length) ||\n         items[items.length - 1];\n}\n"
            "  const st = {\n    cursors: 1\n}\n</script>\n</body>\n</html>")
    out = brand_page(html)
    assert "None of these)/.test(title)) return null;" in out                      # a missing option title never becomes "the last item"
    assert "const leaving = (i) => i.anim && (i.anim.k === \"out\" || i.anim.k === \"yank\")" in out
    assert "if (!r.alfredLaid) { r.alfredLaid = true; r.anim" in out and "{{img:" in out and "const k = Math.min(1, (H * 0.9) / total)" in out


def test_tool_dispatch_reaches_the_new_tools(tmp_path, fake):
    b = _board(tmp_path, fake)
    assert "ask the user first" in call_interface_tool(b, "search_models", {"query": "barrel"})
    assert "Barrel_01" in call_interface_tool(b, "search_models", {"query": "barrel", "agreed": True})
    assert "Downloaded Barrel_01" in call_interface_tool(b, "download_model", {"number": 1})
    assert "isn't available" in call_interface_tool(None, "search_models", {"query": "x"})
