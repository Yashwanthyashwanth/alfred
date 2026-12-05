"""The presentation window process: `python -m alfred.display.window --port P --token T`.

A pywebview (Edge WebView2) window plus a small local control server. Only the Alfred app,
which knows the random token, can drive it. Files are served only from folders the app allows
for the current gallery, never .env or other secrets.
"""

from __future__ import annotations

import argparse
import html
import json
import mimetypes
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import webview

HOME = """<!doctype html><html><head><meta charset="utf-8"><title>Alfred Display</title>
<style>body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
background:#0f1115;color:#c3c9d6;font:16px Segoe UI,sans-serif}</style></head>
<body><div>Alfred will show things here.</div></body></html>"""

GALLERY = """<!doctype html><html><head><meta charset="utf-8"><title>{title}</title><style>
body{{margin:0;background:#0f1115;color:#e8ebf2;font:15px Segoe UI,sans-serif}}
h1{{font-weight:600;font-size:20px;margin:16px 20px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:12px;padding:0 20px 20px}}
figure{{margin:0;background:#171a21;border-radius:12px;overflow:hidden;cursor:zoom-in}}
img{{width:100%;display:block;aspect-ratio:16/10;object-fit:cover}}
figcaption{{padding:8px 10px;color:#8b93a7;font-size:13px}}
#big{{position:fixed;inset:0;background:rgba(0,0,0,.92);display:none;align-items:center;justify-content:center}}
#big img{{max-width:96vw;max-height:92vh;width:auto;aspect-ratio:auto;object-fit:contain}}
#big .cap{{position:fixed;bottom:12px;left:0;right:0;text-align:center;color:#c3c9d6}}
</style></head><body><h1>{title}</h1><div class="grid">{items}</div>
<div id="big" onclick="hideBig()"><img id="bigimg"><div class="cap" id="bigcap"></div></div>
<script>
const items = {data};
let cur = -1;
function showBig(i){{ if(i<0||i>=items.length) return; cur=i; const b=document.getElementById('big');
  document.getElementById('bigimg').src=items[i].src; document.getElementById('bigcap').innerText=items[i].cap;
  b.style.display='flex'; }}
function hideBig(){{ document.getElementById('big').style.display='none'; cur=-1; }}
function next(d){{ showBig(cur<0?0:Math.min(Math.max(cur+d,0),items.length-1)); }}
document.addEventListener('keydown', e => {{ if(e.key==='ArrowRight') next(1); if(e.key==='ArrowLeft') next(-1); if(e.key==='Escape') hideBig(); }});
</script></body></html>"""

SECRET_PARTS = (".env", ".ssh", "id_rsa", "credentials", ".pem", ".key")


class State:
    def __init__(self, token: str):
        self.token = token
        self.window: webview.Window | None = None
        self.allowed: list[Path] = []
        self.pages: dict[str, str] = {}
        self.fullscreen = False


def make_handler(state: State, port: int):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code: int, body: bytes, ctype: str = "application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/ping":
                return self._send(200, b'{"ok":true}')
            if u.path.startswith("/page/"):
                page = state.pages.get(u.path.split("/")[-1])
                return self._send(200 if page else 404, (page or "gone").encode(), "text/html; charset=utf-8")
            if u.path == "/file":
                if q.get("t", [""])[0] != state.token:
                    return self._send(403, b"forbidden", "text/plain")
                p = Path(q.get("p", [""])[0]).resolve()
                low = str(p).lower()
                ok = (p.is_file() and not any(s in low for s in SECRET_PARTS)
                      and any(p == r or r in p.parents for r in state.allowed))
                if not ok:
                    return self._send(403, b"forbidden", "text/plain")
                ctype = mimetypes.guess_type(str(p))[0] or ("image/avif" if p.suffix == ".avif" else "application/octet-stream")
                return self._send(200, p.read_bytes(), ctype)
            return self._send(404, b"not found", "text/plain")

        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            try:
                cmd = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self._send(400, b'{"error":"bad json"}')
            if cmd.get("token") != state.token:
                return self._send(403, b'{"error":"forbidden"}')
            try:
                result = run_command(state, port, cmd)
                return self._send(200, json.dumps({"ok": True, "result": result}).encode())
            except Exception as e:
                return self._send(500, json.dumps({"ok": False, "error": str(e)}).encode())
    return H


def _screen():
    s = webview.screens[0] if webview.screens else None
    return (s.width, s.height) if s else (1920, 1080)


def bring_to_front(w) -> None:
    """Show, un-minimise and raise the window above the Alfred app.

    Uses plain Win32 calls (safe from any thread); pywebview's restore()/on_top from the
    control thread could deadlock the GUI thread."""
    w.show()
    try:
        import win32con
        import win32gui
        hwnds = []
        win32gui.EnumWindows(lambda h, _: hwnds.append(h) if win32gui.GetWindowText(h).startswith(
            "Alfred Display") else None, None)
        for h in hwnds:
            if win32gui.IsIconic(h):
                win32gui.ShowWindow(h, win32con.SW_RESTORE)
            # topmost then not-topmost raises it above other windows without pinning it
            flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW
            win32gui.SetWindowPos(h, win32con.HWND_TOPMOST, 0, 0, 0, 0, flags)
            win32gui.SetWindowPos(h, win32con.HWND_NOTOPMOST, 0, 0, 0, 0, flags)
    except Exception:
        pass


def run_command(state: State, port: int, cmd: dict):
    w = state.window
    a = cmd.get("action")
    if a == "allow":
        state.allowed = [Path(p).resolve() for p in cmd.get("roots", [])]
        return "ok"
    if a in ("open_url", "show_html", "gallery") and w is not None:
        bring_to_front(w)
    if a == "open_url":
        w.load_url(cmd["url"])
        if cmd.get("title"):
            w.set_title(f"Alfred Display - {cmd['title']}")
        return "opened"
    if a == "show_html":
        pid = uuid.uuid4().hex
        state.pages[pid] = cmd["html"]
        w.load_url(f"http://127.0.0.1:{port}/page/{pid}")
        return "shown"
    if a == "gallery":
        items = []
        data = []
        for it in cmd.get("items", []):
            src = f"http://127.0.0.1:{port}/file?t={state.token}&p={quote(it['path'])}"
            cap = html.escape(it.get("caption", ""))
            data.append({"src": src, "cap": it.get("caption", "")})
            items.append(f'<figure onclick="showBig({len(items)})"><img src="{src}" loading="lazy">'
                         f'<figcaption>{cap}</figcaption></figure>')
        pid = uuid.uuid4().hex
        state.pages[pid] = GALLERY.format(title=html.escape(cmd.get("title", "Photos")),
                                          items="".join(items), data=json.dumps(data))
        if cmd.get("open_first"):
            state.pages[pid] = state.pages[pid].replace("</script>", "showBig(0);</script>")
        w.load_url(f"http://127.0.0.1:{port}/page/{pid}")
        w.set_title(f"Alfred Display - {cmd.get('title', 'Photos')}")
        return f"showing {len(items)} photos"
    if a == "window":
        op = cmd.get("op")
        if op == "fullscreen":
            if not state.fullscreen:
                w.toggle_fullscreen()
                state.fullscreen = True
        elif op == "exit_fullscreen":
            if state.fullscreen:
                w.toggle_fullscreen()
                state.fullscreen = False
        elif op == "maximize":
            w.show()
            w.maximize()
        elif op == "minimize":
            w.minimize()
        elif op == "restore":
            bring_to_front(w)
        elif op == "resize":
            w.resize(int(cmd.get("width", 1100)), int(cmd.get("height", 750)))
        elif op == "move":
            w.move(int(cmd.get("x", 100)), int(cmd.get("y", 100)))
        elif op == "on_top":
            w.on_top = bool(cmd.get("value", True))
        elif op in ("half", "left_half", "right_half", "top_half", "bottom_half", "center",
                    "smaller", "bigger"):
            if state.fullscreen:
                w.toggle_fullscreen()
                state.fullscreen = False
            bring_to_front(w)
            sw, sh = _screen()
            if op in ("half", "left_half"):
                w.resize(sw // 2, sh - 60)
                w.move(0, 0)
            elif op == "right_half":
                w.resize(sw // 2, sh - 60)
                w.move(sw // 2, 0)
            elif op == "top_half":
                w.resize(sw, sh // 2)
                w.move(0, 0)
            elif op == "bottom_half":
                w.resize(sw, sh // 2)
                w.move(0, sh // 2 - 40)
            else:
                f = {"smaller": 0.75, "bigger": 1.3}.get(op, 1.0)
                nw = max(480, min(sw, int(w.width * f)))
                nh = max(320, min(sh - 60, int(w.height * f)))
                w.resize(nw, nh)
                w.move((sw - nw) // 2, max(0, (sh - nh) // 2 - 30))
        elif op == "hide":
            if state.fullscreen:
                w.toggle_fullscreen()
                state.fullscreen = False
            w.load_html(HOME)   # stops any video/sound
            w.hide()
        elif op == "show":
            bring_to_front(w)
        return op
    if a == "js":
        return w.evaluate_js(cmd["code"])
    if a == "state":
        return {"url": w.get_current_url(), "fullscreen": state.fullscreen,
                "width": w.width, "height": w.height}
    raise ValueError(f"unknown action {a}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--token", required=True)
    args = ap.parse_args()
    state = State(args.token)
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(state, args.port))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    state.window = webview.create_window("Alfred Display", html=HOME, width=1100, height=750,
                                         background_color="#0f1115")

    def on_closing():
        # closing the window just hides it; Alfred can bring it back
        run_command(state, args.port, {"action": "window", "op": "hide"})
        return False
    state.window.events.closing += on_closing
    webview.start(private_mode=False, storage_path=str(Path.home() / ".alfred" / "display-profile"))
    srv.shutdown()


if __name__ == "__main__":
    main()
