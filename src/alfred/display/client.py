"""Drive the presentation window from the app, Live voice and typed chat."""

from __future__ import annotations

import json
import re
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote_plus

import httpx

from . import system

DISPLAY_TOOLS = [
    ("show_photos", "Find and show pictures by what's in them (looks at them), or the latest photos.",
     {"query": ("STRING", "what/who to find, e.g. 'my father'; empty = latest"),
      "folder": ("STRING", "optional folder to search"),
      "count": ("INTEGER", "for latest photos, default 12")}, []),
    ("show_file", "Show a file by name, path or number (close names are matched).",
     {"name": ("STRING", "file name or path")}, ["name"]),
    ("display_scroll", "Scroll the page in the display window.",
     {"direction": ("STRING", "down, up, top or bottom"),
      "amount": ("INTEGER", "screens to scroll, default 1")}, ["direction"]),
    ("display_open_link", "Click a link or button on the page in the display window by its visible "
     "text (e.g. a headline or 'OneIndia').", {"text": ("STRING", "part of the link's text")}, ["text"]),
    ("open_website", "Open a website in the display window.",
     {"url": ("STRING", "full address, e.g. https://www.bbc.com/news")}, ["url"]),
    ("web_search", "Search the web and show the results in the display window.",
     {"query": ("STRING", "what to search for")}, ["query"]),
    ("show_news", "Show the latest news on a topic (or top stories) in the display window.",
     {"topic": ("STRING", "topic, place or empty for top stories")}, []),
    ("play_youtube", "Find and play a YouTube video in the display window.",
     {"query": ("STRING", "what to play, e.g. 'lofi music' or a video title")}, ["query"]),
    ("media_control", "Control the video playing in the display window.",
     {"action": ("STRING", "play, pause, mute, unmute, forward, back, or restart")}, ["action"]),
    ("display_window", "Control your own display window (no screen sharing needed).",
     {"action": ("STRING", "fullscreen, exit_fullscreen, maximize, minimize (hide to taskbar), "
                           "restore (bring back), half / left_half / right_half / top_half / "
                           "bottom_half (half the screen), smaller, bigger, center, resize, move, close"),
      "width": ("INTEGER", "for resize"), "height": ("INTEGER", "for resize"),
      "x": ("INTEGER", "for move"), "y": ("INTEGER", "for move")}, ["action"]),
    ("set_volume", "Change the laptop's sound volume.",
     {"level": ("INTEGER", "0-100, absolute"), "change": ("INTEGER", "relative, e.g. +10 or -20"),
      "mute": ("BOOLEAN", "true to mute, false to unmute")}, []),
    ("set_brightness", "Change the laptop screen brightness.",
     {"level": ("INTEGER", "5-100, absolute"), "change": ("INTEGER", "relative, e.g. +10 or -20")}, []),
]
DISPLAY_TOOL_NAMES = {n for n, *_ in DISPLAY_TOOLS}
DISPLAY_PROMPT = """

You have a display window for photos, news, websites and videos (display tools)."""

MEDIA_JS = {
    "play": "document.querySelector('video')?.play(); 'ok'",
    "pause": "document.querySelector('video')?.pause(); 'ok'",
    "mute": "(v=>{if(v)v.muted=true})(document.querySelector('video')); 'ok'",
    "unmute": "(v=>{if(v)v.muted=false})(document.querySelector('video')); 'ok'",
    "forward": "(v=>{if(v)v.currentTime+=10})(document.querySelector('video')); 'ok'",
    "back": "(v=>{if(v)v.currentTime-=10})(document.querySelector('video')); 'ok'",
    "restart": "(v=>{if(v)v.currentTime=0})(document.querySelector('video')); 'ok'",
}


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def youtube_video_id(query: str) -> str | None:
    """First video id from YouTube's search page (no API key needed)."""
    r = httpx.get("https://www.youtube.com/results", params={"search_query": query},
                  headers={"Accept-Language": "en-US,en;q=0.9",
                           "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                  timeout=10, follow_redirects=True)
    m = re.search(r'"videoRenderer":\{"videoId":"([\w-]{11})"', r.text) or re.search(r'"videoId":"([\w-]{11})"', r.text)
    return m.group(1) if m else None


def fetch_news(topic: str = "", n: int = 20) -> list[dict]:
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime
    url = (f"https://news.google.com/rss/search?q={quote_plus(topic)}&hl=en-IN&gl=IN&ceid=IN:en"
           if topic else "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en")
    r = httpx.get(url, timeout=10, follow_redirects=True,
                  headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
    out = []
    for it in ET.fromstring(r.content).iter("item"):
        title = it.findtext("title") or ""
        src = it.findtext("source") or ""
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        try:
            when = parsedate_to_datetime(it.findtext("pubDate")).astimezone().strftime("%d %b %H:%M")
        except Exception:
            when = ""
        out.append({"title": title, "source": src, "when": when, "link": it.findtext("link") or ""})
        if len(out) >= n:
            break
    return out


def news_page(topic: str, items: list[dict]) -> str:
    import html as h
    rows = "".join(
        f'<a class="item" href="{h.escape(i["link"])}"><div class="t">{h.escape(i["title"])}</div>'
        f'<div class="m">{h.escape(i["source"])} &middot; {h.escape(i["when"])}</div></a>' for i in items)
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>News</title><style>
body{{margin:0;background:#0f1115;color:#e8ebf2;font:16px Segoe UI,sans-serif}}
h1{{font-size:22px;font-weight:600;margin:18px 22px 8px}}
.list{{padding:0 22px 22px;display:grid;gap:8px}}
.item{{display:block;background:#171a21;border-radius:12px;padding:12px 14px;color:inherit;text-decoration:none}}
.item:hover{{background:#1d2130}} .t{{font-size:17px;line-height:1.35}} .m{{color:#8b93a7;font-size:13px;margin-top:4px}}
</style></head><body><h1>{h.escape('News: ' + topic if topic else 'Top stories')}</h1>
<div class="list">{rows}</div></body></html>"""


class DisplayClient:
    def __init__(self, store, media_roots: list[Path], extra_roots=lambda: []):
        self.store = store
        self.media_roots = media_roots
        self.extra_roots = extra_roots   # callable -> shared workspace folders
        self.port = None
        self.token = None
        self.proc: subprocess.Popen | None = None
        self._shown: dict[str, tuple[float, set[str]]] = {}   # query -> (when, pictures shown)
        self.on_action = lambda text: None

    # ---- process ------------------------------------------------------------------------

    def _alive(self) -> bool:
        if self.proc is None or self.proc.poll() is not None:
            return False
        try:
            return httpx.get(f"http://127.0.0.1:{self.port}/ping", timeout=1).status_code == 200
        except httpx.HTTPError:
            return False

    def ensure(self) -> None:
        if self._alive():
            return
        if self.proc is not None and self.proc.poll() is None:
            # window process exists but is busy: wait for it rather than opening a second one
            for _ in range(50):
                time.sleep(0.1)
                if self._alive():
                    return
            self.proc.terminate()
        self.port = _free_port()
        self.token = secrets.token_urlsafe(24)
        self.proc = subprocess.Popen([sys.executable, "-m", "alfred.display.window",
                                      "--port", str(self.port), "--token", self.token],
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for _ in range(100):
            if self._alive():
                return
            time.sleep(0.1)
        raise RuntimeError("the display window didn't start")

    def cmd(self, action: str, **kw):
        self.ensure()
        r = httpx.post(f"http://127.0.0.1:{self.port}/cmd", timeout=20,
                       content=json.dumps({"token": self.token, "action": action, **kw}))
        body = r.json()
        if not body.get("ok"):
            raise RuntimeError(body.get("error", "display error"))
        return body.get("result")

    def close(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()

    # ---- tools ----------------------------------------------------------------------------

    def _find_photos(self, query: str, count: int) -> list[dict]:
        items: list[dict] = []
        if query:
            words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2]
            if words:
                cond = " OR ".join(["LOWER(COALESCE(f.caption,'') || ' ' || COALESCE(o.value,'')) LIKE ?"] * len(words))
                rows = self.store.conn.execute(
                    "SELECT f.id, f.ts, f.image_ref, f.caption, "
                    "group_concat(COALESCE(o.slot,'') || ' ' || COALESCE(o.value,''), ' ') AS obs FROM frame f "
                    f"LEFT JOIN observation o ON o.frame_id = f.id WHERE {cond} "
                    "GROUP BY f.id ORDER BY f.ts DESC LIMIT 400", [f"%{w}%" for w in words]).fetchall()

                def score(r):
                    text = f"{r['caption'] or ''} {r['obs'] or ''}".lower()
                    hits = sum(w in text for w in words)
                    labelled = 2 if "photo_note" in text or "photo:" in text else 0
                    return (hits + labelled, r["ts"])
                rows = sorted(rows, key=score, reverse=True)[:count]
                for r in rows:
                    p = Path(self.store.data_dir) / r["image_ref"]
                    if p.exists():
                        items.append({"path": str(p), "caption": time.strftime("%d %b %H:%M  ", time.localtime(r["ts"]))
                                      + (r["caption"] or "").replace("event: ", "")})
        if not items:
            for root in self.media_roots:
                if root.exists() and root.name == "alfred-photos":
                    for p in sorted(root.glob("*.jpg"), key=lambda p: p.stat().st_mtime, reverse=True)[:count]:
                        items.append({"path": str(p), "caption": time.strftime("%d %b %H:%M", time.localtime(p.stat().st_mtime))})
        return items[:count]

    picker = None   # vision.picker.Picker, set by the app

    def show_photos(self, query: str = "", count: int = 12, folder: str = "") -> str:
        m = re.search(r"\d[\d.\s]{3,}\d", query or "")
        if m:   # a file number was mentioned ("204554", "204.554"): open that file
            return self.show_file(re.sub(r"\D", "", m.group(0)))
        if query and self.picker is not None:
            return self._pick_and_show(query, folder or None)
        items = self._find_photos(query, max(1, min(int(count or 12), 60)))
        if not items:
            return f"I couldn't find any photos{' of ' + query if query else ''}."
        roots = [str(r) for r in self.media_roots] + [str(r) for r in self.extra_roots()]
        self.cmd("allow", roots=roots)
        title = f"Photos: {query}" if query else "Latest photos"
        self.cmd("gallery", items=items, title=title)
        self.on_action(f"showing {len(items)} photos ({query or 'latest'})")
        return f"Showing {len(items)} photos{' matching ' + repr(query) if query else ''} in the display window."

    def _all_roots(self) -> list[Path]:
        return [r for r in list(self.media_roots) + list(self.extra_roots()) if r.exists()]

    def find_file(self, name: str) -> Path | None:
        """Exact path, the newest file whose path contains `name`, or the closest name."""
        self.last_fuzzy = None
        p = Path(name).expanduser()
        if p.is_absolute() and p.is_file():
            return p
        parts = [x for x in name.replace("\\", "/").lower().strip("/ ").split("/") if x]
        if not parts:
            return None
        *dirs, base = parts
        hits = []
        for root in self._all_roots():
            for f in root.rglob("*"):
                rel = f.relative_to(root.parent).as_posix().lower()
                if f.is_file() and base in f.name.lower() and all(d in rel for d in dirs):
                    hits.append(f)
                    if len(hits) > 200:
                        break
        if hits:
            return max(hits, key=lambda f: f.stat().st_mtime)
        return self._closest(base)

    def _closest(self, base: str) -> Path | None:
        """Misheard names: '2045554' -> 204554.jpg (digits compared on their own)."""
        import difflib
        key = re.sub(r"\D", "", base) or base.split(".")[0]
        best, score = None, 0.0
        for root in self._all_roots():
            for f in root.rglob("*"):
                if not f.is_file():
                    continue
                cand = re.sub(r"\D", "", f.stem) if key.isdigit() else f.stem.lower()
                if not cand:
                    continue
                s = difflib.SequenceMatcher(None, key, cand).ratio()
                if s > score:
                    best, score = f, s
        self.last_fuzzy = (best, score)
        return best if score >= 0.8 else None

    def show_file(self, name: str) -> str:
        from ..tools.workspace import is_secret_path
        f = self.find_file(name)
        if f is None:
            return f"I couldn't find a file matching {name!r} in my folders."
        if is_secret_path(f):
            return "Refused: I never show .env files or other secrets."
        roots = [str(r) for r in self._all_roots()] + [str(f.parent)]
        self.cmd("allow", roots=roots)
        ext = f.suffix.lower()
        if ext in (".jpg", ".jpeg", ".png", ".avif", ".webp", ".gif", ".bmp"):
            cap = f"{f.name} · {time.strftime('%d %b %Y %H:%M', time.localtime(f.stat().st_mtime))}"
            self.cmd("gallery", items=[{"path": str(f), "caption": cap}], title=f.name, open_first=True)
        else:
            src = f"http://127.0.0.1:{self.port}/file?t={self.token}&p={quote_plus(str(f))}"
            self.cmd("open_url", url=src, title=f.name)
        self.on_action(f"showing {f}")
        fz = getattr(self, "last_fuzzy", None)
        if fz and fz[0] == f and f.stem.lower() not in name.lower():
            self.last_fuzzy = None
            return f"No exact match for {name!r}; the closest is {f.name}, showing it. Ask if it's the right one."
        return f"Showing {f.name} ({f}) in the display window."

    def display_scroll(self, direction: str = "down", amount: int = 1) -> str:
        n = max(1, min(int(amount or 1), 20))
        js = {"down": f"window.scrollBy(0, innerHeight*0.85*{n})",
              "up": f"window.scrollBy(0, -innerHeight*0.85*{n})",
              "top": "window.scrollTo(0, 0)",
              "bottom": "window.scrollTo(0, document.body.scrollHeight)"}.get(direction.lower(), "")
        if not js:
            return f"unknown scroll direction {direction}"
        self.cmd("js", code=js + "; 'ok'")
        return f"scrolled {direction}"

    def display_open_link(self, text: str) -> str:
        code = ("(q=>{q=q.toLowerCase(); const els=[...document.querySelectorAll('a,button,[role=link]')]"
                ".filter(e=>e.offsetParent!==null && (e.innerText||e.getAttribute('aria-label')||'')"
                ".toLowerCase().includes(q)); if(!els.length) return 'not found'; els[0].click();"
                " return (els[0].innerText||'').trim().slice(0,80) || 'clicked';})(" + json.dumps(text) + ")")
        r = self.cmd("js", code=code)
        return f"clicked: {r}" if r != "not found" else f"I couldn't find a link with {text!r} on the page."

    def _pick_and_show(self, query: str, folder: str | None) -> str:
        # asked again for the same thing soon after: they want a different picture
        key = query.strip().lower()
        prev_t, prev = self._shown.get(key, (0.0, set()))
        exclude = prev if time.time() - prev_t < 300 else set()
        out = self.picker.pick(query, folder, exclude=exclude)
        chosen = out["chosen"]
        if not chosen and exclude and not out["reason"].startswith("I don't know"):
            return (f"I've already shown every picture I found for {query!r}. If you know the file name, "
                    "I can open it with show_file.")
        if not chosen:
            return f"I couldn't find any pictures for {query!r}: {out['reason']}."
        self._shown[key] = (time.time(), exclude | {str(p) for p in chosen})
        roots = [str(r) for r in self._all_roots()] + [str(p.parent) for p in chosen]
        self.cmd("allow", roots=roots)
        items = [{"path": str(p), "caption": f"{i + 1}. {p.name}"} for i, p in enumerate(chosen)]
        sure = out["confident"] and len(chosen) >= 1
        if sure:
            items = items[:1]
        self.cmd("gallery", items=items, title=(query if sure else f"{query}? (my best guesses)"),
                 open_first=sure)
        self.on_action(f"photo search {query!r}: {', '.join(p.name for p in chosen)}")
        if sure:
            return f"Showing {chosen[0].name}: {out['reason']}"
        names = ", ".join(f"{i + 1}) {p.name}" for i, p in enumerate(chosen))
        return (f"Not sure, so I'm showing my best guesses: {names}. Reason: {out['reason']} "
                "Say you're assuming and ask which one is right; then remember_fact.")

    def open_website(self, url: str) -> str:
        if not re.match(r"https?://", url):
            url = "https://" + url
        self.cmd("open_url", url=url, title=url)
        self.on_action(f"opened {url}")
        return f"Opened {url} in the display window."

    def web_search(self, query: str) -> str:
        # DuckDuckGo: Google shows a robot check to embedded windows
        self.cmd("open_url", url=f"https://duckduckgo.com/?q={quote_plus(query)}", title=query)
        self.on_action(f"searched the web for {query!r}")
        return f"Showing web results for {query!r}."

    def show_news(self, topic: str = "") -> str:
        """Headlines from Google News' public RSS feed, laid out as a page Alfred controls."""
        items = fetch_news(topic)
        if not items:
            return f"I couldn't fetch news{' about ' + topic if topic else ''} right now."
        self.cmd("show_html", html=news_page(topic, items))
        self.on_action(f"showing news: {topic or 'top stories'}")
        heads = "; ".join(i["title"] for i in items[:5])
        return f"Showing {len(items)} headlines{' about ' + topic if topic else ''}. Top ones: {heads}"

    def play_youtube(self, query: str) -> str:
        vid = youtube_video_id(query)
        if not vid:
            self.cmd("open_url", url=f"https://www.youtube.com/results?search_query={quote_plus(query)}")
            return f"I opened YouTube results for {query!r}; I couldn't pick a video automatically."
        self.cmd("open_url", url=f"https://www.youtube.com/watch?v={vid}&autoplay=1", title=query)
        for _ in range(16):   # start playback once the player exists
            time.sleep(0.5)
            try:
                if self.cmd("js", code="(v=>{if(!v)return 'none'; v.play(); return v.paused?'paused':'playing'})"
                                        "(document.querySelector('video'))") == "playing":
                    break
            except Exception:
                pass
        self.on_action(f"playing YouTube: {query}")
        return f"Playing {query!r} from YouTube in the display window."

    def media_control(self, action: str) -> str:
        js = MEDIA_JS.get(action.lower().strip())
        if not js:
            return f"unknown media action {action}"
        self.cmd("js", code=js)
        return f"video: {action}"

    def display_window(self, action: str, width: int = 0, height: int = 0, x: int = 0, y: int = 0) -> str:
        op = {"close": "hide", "exit": "exit_fullscreen", "full_screen": "fullscreen"}.get(action, action)
        kw = {}
        if op == "resize":
            kw = {"width": width or 1100, "height": height or 750}
        elif op == "move":
            kw = {"x": x, "y": y}
        elif op == "on_top":
            kw = {"value": True}
        self.cmd("window", op=op, **kw)
        self.on_action(f"display window: {op}")
        return f"display window: {op}"

    def set_volume(self, level: int | None = None, change: int | None = None, mute: bool | None = None) -> str:
        r = system.set_volume(level, change, mute)
        self.on_action(r)
        return r

    def set_brightness(self, level: int | None = None, change: int | None = None) -> str:
        r = system.set_brightness(level, change)
        self.on_action(r)
        return r


def call_display_tool(client: DisplayClient | None, name: str, args: dict) -> str:
    if client is None:
        return "The display window isn't available in this session."
    try:
        return str(getattr(client, name)(**args))
    except Exception as e:
        return f"{name} failed: {e}"
