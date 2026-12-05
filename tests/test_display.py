from alfred.display.client import DISPLAY_TOOLS, DisplayClient, news_page
from alfred.memory import MemoryStore


def test_news_page_escapes_and_links():
    page = news_page("Bengaluru <b>", [{"title": "Rain & traffic <today>", "source": "The Hindu",
                                       "when": "05 Dec 21:20", "link": "https://example.com/a?x=1&y=2"}])
    assert "Rain &amp; traffic &lt;today&gt;" in page
    assert 'href="https://example.com/a?x=1&amp;y=2"' in page
    assert "News: Bengaluru &lt;b&gt;" in page


def test_tool_declarations_are_well_formed():
    names = [n for n, *_ in DISPLAY_TOOLS]
    assert len(names) == len(set(names))
    for _name, desc, props, req in DISPLAY_TOOLS:
        assert desc and all(r in props for r in req)


def test_find_photos_matches_memory_captions(tmp_path):
    store = MemoryStore(tmp_path / "m.db", tmp_path)
    (tmp_path / "history").mkdir()
    img = tmp_path / "history" / "a.avif"
    img.write_bytes(b"x")
    fid = store.add_frame("history/a.avif", caption="event: Mom visited with sweets")
    store.add_observation("people", "Mom", frame_id=fid)
    store.add_frame("history/missing.avif", caption="event: mom again")   # file gone: skipped
    d = DisplayClient(store, [tmp_path / "alfred-photos"])
    items = d._find_photos("photos of mom", 10)
    assert len(items) == 1 and items[0]["path"].endswith("a.avif") and "Mom visited" in items[0]["caption"]


def test_find_file_by_name_and_folder(tmp_path):
    store = MemoryStore(tmp_path / "m.db", tmp_path)
    ev = tmp_path / "events" / "2026-12-05"
    ev.mkdir(parents=True)
    (ev / "204554.jpg").write_bytes(b"x")
    (ev / "210000.jpg").write_bytes(b"x")
    d = DisplayClient(store, [tmp_path / "events"])
    assert d.find_file("events/204554.jpg").name == "204554.jpg"
    assert d.find_file("204554").name == "204554.jpg"
    assert d.find_file("nope.jpg") is None
