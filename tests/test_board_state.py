"""The model decides: it can read the board, bring the last search results back without searching, remove ONE thing,
and every tool answers with what is on the board now. These replay the conversation that went wrong ("show me the list
again" -> it read the list aloud, then cleared the whole board and typed a text card; "delete this" -> cleared everything)."""

from types import SimpleNamespace

import httpx

from alfred.interface import board as board_mod
from alfred.interface.board import NONE_TITLE, Board, call_interface_tool
from alfred.interface.models_online import Result


class Page:
    """A stand-in for the board page: keeps the items it was told to show, answers /state, and handles `yank` the way the
    real page does for a title or path it can find (and does nothing for one it can't)."""

    def __init__(self, monkeypatch, board):
        self.items = [{"type": "widget", "title": "Alfred"}]
        self.sent = []
        monkeypatch.setattr(board, "_post", self.post)
        monkeypatch.setattr(board_mod.httpx, "get", self.get)

    def post(self, cmd):
        self.sent.append(cmd)
        a = cmd["a"]
        if a == "add_card":
            self.items.append({"type": "card", "title": cmd["title"], "body": cmd.get("body", "")})
        elif a in ("hand", "add_img"):
            self.items.append({"type": "model", "src": "/media/" + cmd["src"]})
        elif a == "yank":
            key = cmd["title"].lower()
            hit = next((i for i in self.items if key in (i.get("title") or "").lower() or key in (i.get("src") or "").lower()), None)
            if hit:
                self.items.remove(hit)
        elif a == "clear":
            self.items.clear()
        return True

    def get(self, url, timeout=0):
        return SimpleNamespace(json=lambda: {"items": list(self.items)})

    def titles(self):
        return [i.get("title") or i.get("src") for i in self.items if i["type"] != "widget"]


def make(tmp_path, monkeypatch, open_=True, results=True):
    b = Board(tmp_path / "interface", tmp_path / "props")
    page = Page(monkeypatch, b)
    b.is_open = open_
    if results:
        b.online.last_query = "Earth"
        b.online.results = [Result(i, "sketchfab", f"id{i}", t, "x", "CC", 1000, 5.0, "https://x", thumb="https://t/x.jpg")
                            for i, t in enumerate(["Kokeshi earth", "Death Earth", "Earth", "Earth 2"], 1)]
    fetched = []

    def fetch_thumbs(folder):
        fetched.append(1)
        folder.mkdir(parents=True, exist_ok=True)
        for r in b.online.results:
            (folder / f"9-{r.n}.jpg").write_bytes(b"jpg")
        return {r.n: f"9-{r.n}.jpg" for r in b.online.results}
    b.online.fetch_thumbs = fetch_thumbs
    return b, page, fetched


def add_prop(page, src="downloads/earth/earth.glb"):
    page.items.append({"type": "model", "src": "/media/" + src})


# ---- state the model can read -------------------------------------------------------------------------------

def test_status_says_what_is_on_the_board_and_what_options_are_remembered(tmp_path, monkeypatch):
    b, page, _ = make(tmp_path, monkeypatch)
    add_prop(page, "downloads/sketchfab/lamborghini-aventador-888e/lamborghini-aventador.glb")
    out = b.status()
    assert out.startswith("On the board: lamborghini aventador (model).")
    assert "Search options for 'Earth', not on the board (show_options puts them back): 1. Kokeshi earth; 2. Death Earth" in out
    b.show_options()
    assert "on the board now" in b.status() and "lamborghini aventador (model)" in b.status()           # the cards aren't "things"
    b.is_open = False
    assert b.status().startswith("The board is closed.")
    b.is_open = True
    page.items.clear()
    page.items.append({"type": "widget"})
    b.online.results = []
    assert b.status() == "On the board: nothing."


def test_every_board_tool_answer_ends_with_the_board_state_but_look_and_props_do_not_repeat_it(tmp_path, monkeypatch):
    b, page, _ = make(tmp_path, monkeypatch)
    monkeypatch.setattr(b, "props", lambda: ["models/sample_rocket.glb"])
    add_prop(page, "models/sample_rocket.glb")
    out = call_interface_tool(b, "board", {"action": "card", "title": "PLAN", "text": "hi"})
    assert out.startswith("Card added.") and "\n[On the board:" in out and "PLAN (card)" in out
    assert call_interface_tool(b, "show_options", {}).count("[On the board") == 1
    assert call_interface_tool(b, "board", {"action": "look"}).startswith("On the board:")
    assert "[" not in call_interface_tool(b, "board", {"action": "props"})
    assert call_interface_tool(b, "board", {"action": "clear"}).startswith("Board: cleared everything")


# ---- "show me the list again" ----------------------------------------------------------------------------------

def test_the_remembered_options_come_back_with_previews_without_searching(tmp_path, monkeypatch):
    b, page, fetched = make(tmp_path, monkeypatch)
    b.online.search = lambda q: (_ for _ in ()).throw(AssertionError("must not search again"))
    add_prop(page)                                                                  # the Earth the user just downloaded
    out = b.show_options()
    assert out.startswith("Put the 4 options back on the board with previews")
    cards = [i for i in page.items if i["type"] == "card"]
    assert [c["title"] for c in cards] == ["1. Kokeshi earth", "2. Death Earth", "3. Earth", "4. Earth 2", NONE_TITLE]
    assert cards[0]["body"].startswith("{{img:/media/.options/9-1.jpg}}") and page.titles()[0] == "/media/downloads/earth/earth.glb"
    assert fetched == [1]
    assert b.show_options() == "The options are already on the board."             # nothing doubled
    assert b.show_options(False) == "Hid the options from the board; I still remember them."
    assert [i for i in page.items if i["type"] == "card"] == [] and "/media/downloads/earth/earth.glb" in page.titles()   # the prop stayed
    b.show_options()                                                                # and back again: the previews are reused
    assert fetched == [1] and len([i for i in page.items if i["type"] == "card"]) == 5


def test_a_partly_cleared_list_is_put_back_whole_and_deleted_previews_are_fetched_again(tmp_path, monkeypatch):
    b, page, fetched = make(tmp_path, monkeypatch)
    b.show_options()
    page.items[:] = [i for i in page.items if i.get("title") not in ("2. Death Earth", NONE_TITLE)]       # two cards were tapped away
    b.show_options()
    titles = [i["title"] for i in page.items if i["type"] == "card"]
    assert sorted(titles) == sorted(["1. Kokeshi earth", "2. Death Earth", "3. Earth", "4. Earth 2", NONE_TITLE])      # once each
    for f in (tmp_path / "props" / ".options").iterdir():
        f.unlink()
    b.show_options(False)
    b.show_options()
    assert len(fetched) == 2                                                        # the files were gone: fetched again


def test_show_options_with_nothing_remembered_or_a_closed_board_says_so(tmp_path, monkeypatch):
    b, page, _ = make(tmp_path, monkeypatch, results=False)
    assert b.show_options().startswith("There are no search results to show")
    b2, _, _ = make(tmp_path, monkeypatch, open_=False)
    assert "The board is closed" in b2.show_options() and "1. Kokeshi earth" in b2.show_options()


# ---- steps that used to be forced are now choices ------------------------------------------------------------

def test_a_search_can_leave_the_board_alone_and_a_download_can_keep_the_options(tmp_path, monkeypatch):
    b, page, _ = make(tmp_path, monkeypatch)
    b.online.search = lambda q: "Free models found:\n1. Earth"
    assert "Free models found" in b.search_models("earth", agreed=True, show=False)
    assert [i for i in page.items if i["type"] == "card"] == []                     # heard, not shown
    b.show_options()
    b.online.download = lambda n: ("downloads/earth/earth.glb", "Downloaded Earth.")
    monkeypatch.setattr(b, "props", lambda: ["downloads/earth/earth.glb"])
    b.download_model(3, keep_options=True)
    assert len([i for i in page.items if i["type"] == "card"]) == 5                 # the list stayed
    b.download_model(3)
    assert [i for i in page.items if i["type"] == "card"] == []                     # default: it goes away


# ---- "delete this" ---------------------------------------------------------------------------------------------

def test_remove_takes_one_thing_off_not_everything(tmp_path, monkeypatch):
    b, page, _ = make(tmp_path, monkeypatch)
    add_prop(page, "downloads/lamborghini/lamborghini-aventador.glb")
    add_prop(page, "downloads/earth/earth.glb")
    b.show_options()
    assert b.remove("lamborghini") == "Removed lamborghini aventador from the board."
    assert page.titles()[0] == "/media/downloads/earth/earth.glb" and len([i for i in page.items if i["type"] == "card"]) == 5
    assert page.sent[-1] == {"a": "yank", "title": "/media/downloads/lamborghini/lamborghini-aventador.glb"}     # its own path
    out = b.remove("spaceship")
    assert out.startswith("Nothing on the board matches 'spaceship'. On the board: earth.")                   # says what IS there


def test_remove_without_a_name_uses_the_held_item_or_the_only_one(tmp_path, monkeypatch):
    b, page, _ = make(tmp_path, monkeypatch, results=False)
    add_prop(page, "a/rocket.glb")
    assert b.remove("") == "Removed rocket from the board."                           # the only thing there
    add_prop(page, "a/rocket.glb")
    add_prop(page, "a/engine.glb")
    out = b.remove("")
    assert out.startswith("I can't tell which one is meant") and "rocket" in out and "engine" in out
    page.items[-1]["g"] = 1                                                          # the engine is in the user's hand
    assert b.remove("") == "Removed engine from the board."
    add_prop(page, "a/rocket2.glb")
    assert b.remove("rocket").startswith("Several things match 'rocket'")
    assert len([i for i in page.items if i["type"] == "model"]) == 2                 # nothing was removed on the ambiguous ask


def test_remove_never_touches_the_option_cards_and_works_through_the_tool_call(tmp_path, monkeypatch):
    b, page, _ = make(tmp_path, monkeypatch)
    add_prop(page, "a/rocket.glb")
    b.show_options()
    out = call_interface_tool(b, "board", {"action": "remove", "name": "Earth"})       # matches option cards by name, not props
    assert out.startswith("Nothing on the board matches 'Earth'")
    assert len([i for i in page.items if i["type"] == "card"]) == 5
    assert call_interface_tool(b, "board", {"action": "remove", "name": "rocket"}).startswith("Removed rocket")


def test_a_closed_or_unreadable_board_is_reported_not_guessed(tmp_path, monkeypatch):
    b, page, _ = make(tmp_path, monkeypatch, open_=False)
    assert b.remove("rocket") == "I can't read the board right now (is it open?)."
    b.is_open = True
    monkeypatch.setattr(board_mod.httpx, "get", lambda url, timeout=0: (_ for _ in ()).throw(httpx.ConnectError("down")))
    assert b.remove("rocket").startswith("I can't read the board")
    assert "can't read what is on it" in b.status()


# ---- the prompt states principles, the tools carry the capabilities --------------------------------------------

def test_the_tools_and_prompt_give_the_model_choices_not_a_script():
    tools = {t[0]: t for t in board_mod.INTERFACE_TOOLS}
    assert {"show_options", "search_models", "download_model", "board"} <= set(tools)
    assert tools["show_options"][2]["show"][0] == "BOOLEAN" and tools["search_models"][2]["show"][0] == "BOOLEAN"
    assert tools["download_model"][2]["keep_options"][0] == "BOOLEAN"
    actions = tools["board"][2]["action"][1]
    assert "remove (ONE item)" in actions and "clear (EVERYTHING" in actions and "look" in actions
    p = board_mod.INTERFACE_PROMPT.format(user="Yashwanth")
    assert "board look" in p and "show_options" in p and "board remove" in p and "ask Yashwanth before searching online" in p
    assert len(p) < 1200 and "download_model only" not in p                              # lean, and no fixed sequence
