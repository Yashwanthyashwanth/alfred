import asyncio

import pytest

from alfred.tools.workspace import Workspace, call_tool, is_secret_path, mentions_secret


def _ws(tmp_path, **kw):
    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / "app.py").write_text("print('hello')\n", encoding="utf-8")
    (tmp_path / "proj" / ".env").write_text("GEMINI_API_KEY=AIzaSuperSecretValue123456\n",
                                            encoding="utf-8")
    (tmp_path / "outside.txt").write_text("nope", encoding="utf-8")
    return Workspace([tmp_path / "proj"], **kw)


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize("p", [".env", "C:\\x\\.env.local", "a/prod.env", "C:\\Users\\y\\.ssh\\id_rsa",
                               "keys/server.pem", "credentials.json"])
def test_secret_paths(p):
    assert is_secret_path(p)


@pytest.mark.parametrize("p", ["app.py", "environment.md", ".envrc", "docs/env/setup.txt"])
def test_normal_paths(p):
    assert not is_secret_path(p)


def test_reads_inside_but_not_outside_or_env(tmp_path):
    ws = _ws(tmp_path)
    assert "hello" in run(call_tool(ws, "read_file", {"path": "app.py"}))
    assert "outside the folders" in run(call_tool(ws, "read_file", {"path": str(tmp_path / "outside.txt")}))
    assert "never touches .env" in run(call_tool(ws, "read_file", {"path": ".env"}))
    assert "never touches .env" in run(call_tool(ws, "read_file", {"path": "sub/../.env"}))


def test_listing_hides_env_contents_and_search_skips_it(tmp_path):
    ws = _ws(tmp_path)
    listing = ws.list_folder(str(tmp_path / "proj"))
    assert ".env  (secret, never read)" in listing and "app.py" in listing
    assert "AIza" not in ws.search_files("*", "GEMINI")


def test_edit_off_by_default_then_needs_approval(tmp_path):
    ws = _ws(tmp_path)
    assert "Editing is off" in run(ws.write_file("app.py", "x"))
    decisions = []

    async def deny(kind, title, detail):
        decisions.append((kind, detail))
        return False
    ws.allow_edit, ws.approver = True, deny
    assert "did not approve" in run(ws.write_file("app.py", mode="replace",
                                                  old_text="hello", new_text="bye"))
    assert "-print('hello')" in decisions[0][1] and "+print('bye')" in decisions[0][1]
    assert "hello" in (tmp_path / "proj" / "app.py").read_text()

    async def allow(kind, title, detail):
        return True
    ws.approver = allow
    assert "saved" in run(ws.write_file("app.py", mode="replace", old_text="hello", new_text="bye"))
    assert "bye" in (tmp_path / "proj" / "app.py").read_text()


def test_cannot_write_env(tmp_path):
    ws = _ws(tmp_path, allow_edit=True, ask_before_edit=False)
    assert "never touches .env" in run(call_tool(ws, "write_file", {"path": ".env", "content": "x"}))


def test_run_command_rules_and_secret_scrub(tmp_path):
    ws = _ws(tmp_path)
    assert "off" in run(ws.run_command("echo hi"))
    ws.allow_run, ws.ask_before_run = True, False
    assert "never" in run(ws.run_command("Get-Content .env"))
    out = run(ws.run_command("Write-Output 'key is AIzaSuperSecretValue123456'"))
    assert "exit code 0" in out and "AIzaSuperSecret" not in out and "[secret removed]" in out
    assert "hello" in run(ws.run_command("python app.py"))


def test_mentions_secret():
    assert mentions_secret("type C:\\proj\\.env")
    assert not mentions_secret("pip install python-dotenv")


def test_readonly_media_folders(tmp_path):
    ws = _ws(tmp_path)
    photos = tmp_path / "alfred-photos"
    photos.mkdir()
    (photos / "p.jpg").write_bytes(b"\xff\xd8 fake")
    ws = Workspace([tmp_path / "proj"], readonly_folders=[photos], allow_edit=True, ask_before_edit=False)
    assert "p.jpg" in ws.list_folder(str(photos))
    assert "outside the folders" in run(call_tool(ws, "write_file", {"path": str(photos / "x.txt"), "content": "x"}))
    assert "read (not change)" in ws.describe()
