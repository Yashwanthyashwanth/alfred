import pytest

from alfred.app.screen import is_blocked_title, text_mentions_env


@pytest.mark.parametrize("title", [
    ".env - Alfred - Visual Studio Code",
    "● .env.local - api - Visual Studio Code",
    "prod.env - Notepad",
    "C:\\Users\\Yashwanth\\Alfred\\.env - Notepad++",
    "*.env - Notepad",
])
def test_env_windows_are_blocked(title):
    assert is_blocked_title(title)


@pytest.mark.parametrize("title", [
    "README.md - Alfred - Visual Studio Code",
    "environment variables - Google Chrome",
    ".envrc - Notepad",
    "Inbox - Gmail",
])
def test_ordinary_windows_are_allowed(title):
    assert not is_blocked_title(title)


def test_typing_env_is_refused():
    assert text_mentions_env("notepad .env")
    assert text_mentions_env("type C:\\Alfred\\.ENV")
    assert not text_mentions_env("open the environment settings")
