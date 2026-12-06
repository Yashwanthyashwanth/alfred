"""The real app state has to build: this is what `alfred` does first. A wrong argument in one constructor
call (like the one that stopped Alfred starting) is a TypeError right here, not in front of Yashwanth."""

from alfred.app.main import AppState
from alfred.interface.board import Board
from alfred.vision.control import MediaControl


def test_app_state_builds_with_the_default_config(tmp_path, monkeypatch):
    monkeypatch.setenv("ALFRED_DATA_DIR", str(tmp_path / "data"))      # never the real data
    monkeypatch.chdir(tmp_path)                                         # no config.toml, no .env, no interface\ folder
    state = AppState()
    assert isinstance(state.media, MediaControl) and isinstance(state.board, Board)
    assert state.board.online.max_faces == 150_000 and state.board.online.max_mb == 120
    assert state.board.props_dir.name == "alfred-props" and state.board.port == 8794
    assert state.media.blocked == state.blocked_title                   # screen recordings use the same blocked titles
    assert state.facts.budget_tokens == 1500 and state.share is None
    assert not (tmp_path / "interface" / "barehands").exists()          # building the state downloads nothing


def test_interface_settings_reach_the_board(tmp_path, monkeypatch):
    monkeypatch.setenv("ALFRED_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.toml").write_text('[interface]\nport = 8801\nmax_faces = 5000\nmax_download_mb = 7\n'
                                          f'props_dir = "{(tmp_path / "my props").as_posix()}"\n', encoding="utf-8")
    state = AppState()
    assert (state.board.port, state.board.online.max_faces, state.board.online.max_mb) == (8801, 5000, 7)
    assert state.board.props_dir == tmp_path / "my props"
