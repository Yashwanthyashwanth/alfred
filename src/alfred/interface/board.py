"""The hand-controlled board ("Alfred, open interface").

Runs barehands (https://github.com/jaredrhod/barehands, AGPL-3.0, (c) Jared Rhodenizer) as a
separate program: a small local web server plus a Chrome page that tracks your hands through the
webcam (Google MediaPipe) and shows 3D props and glass cards (three.js). Its code is downloaded
into `interface/` on first use (git-ignored) and is never copied into Alfred, so Alfred itself stays
under its own licence. Alfred only talks to it over localhost.

Opening: minimise Alfred, release the webcam (Chrome needs it for hand tracking), start the server,
open Chrome full screen, and share that window with Alfred, so Live sees your camera with the props
on top. Closing undoes all of it.
"""

from __future__ import annotations

import ctypes
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

from .blender_gen import BlenderGenerator
from .models_online import OnlineModels, modernise_materials
from .samples import write_samples
from .triposr_gen import PhotoTo3D

REPO_URL = "https://github.com/jaredrhod/barehands"
WINDOW_TITLES = ("alfred board", "barehands")   # the page's <title> (the Chrome app window's title): ours, or the original
PAGE, ORIGINAL_PAGE = "alfred-stage.html", "stage.html"
# The visible "barehands / by jaredrhod" labels, swapped for Alfred's name in a COPY of the page. The original
# file, its copyright header and the LICENSE stay untouched in the downloaded folder.
BRANDING = [
    ("<title>barehands</title>", "<title>Alfred board</title>"),
    ('BAREHANDS<br><span style="color:#a8d8cf;font-size:12px;letter-spacing:0.22em">by jaredrhod</span><br>', "ALFRED<br>"),
    ('toast("barehands v1.0", 2000);', 'toast("Alfred board", 2000);'),
    ("BAREHANDS NEEDS ITS SERVER", "THE BOARD NEEDS ITS SERVER"),
]
OPTIONS_JS = r"""
// ---- Alfred: option cards (search results). Laid out in a clean column that always fits the screen, with a preview
// image where the source gave one, picked by pinch-tap or mouse click, plus a "None of these" card. Cards are titled
// "1. Name" ... and "None of these"; the choice goes to Alfred in the /state heartbeat as `picked`, and Alfred removes
// the cards (the others also recede here at once). A body may start with {{img:/media/...}} = the preview image.
(function alfredOptions() {
  const css = document.createElement("style");
  css.textContent = ".card.picked{border-color:#ffe08a!important;box-shadow:0 0 44px rgba(255,224,138,.6)!important}" +
                    ".card.alfred-option{cursor:pointer}";
  document.head.appendChild(css);
  const numOf = (it) => {
    const t = (it.def && it.def.title) || "";
    const m = /^(\d{1,2})\. /.exec(t);
    return m ? +m[1] : (/^None of these/.test(t) ? 0 : -1);
  };
  const leaving = (i) => i.anim && (i.anim.k === "out" || i.anim.k === "yank");
  const opts = () => items.filter(i => i.type === "card" && i.el.isConnected && !leaving(i) && numOf(i) >= 0);
  function decorate(r) {                                                   // the preview image, once per card
    if (r.alfredDec) return;
    r.alfredDec = true;
    const p = r.el.querySelector("p");
    const m = p && /\{\{img:(\S+?)\}\}\s*/.exec(p.textContent || "");
    if (!m) return;
    p.textContent = p.textContent.replace(m[0], "");
    const img = document.createElement("img");
    img.src = m[1]; img.width = 128; img.height = 96; img.alt = "";
    img.style.cssText = "float:left;width:128px;height:96px;object-fit:cover;border-radius:10px;margin:2px 16px 4px 0;" +
                        "border:1px solid rgba(140,240,225,.4)";
    r.el.insertBefore(img, r.el.firstChild);
    r.el.style.display = "flow-root";
  }
  setInterval(() => {
    const rs = opts().sort((a, b) => (numOf(a) || 99) - (numOf(b) || 99));
    if (!rs.some(r => !r.alfredLaid)) return;                              // nothing new to place: never disturb the others
    rs.forEach(decorate);
    const W = innerWidth, H = innerHeight, gap = 14;
    const hs = rs.map(r => r.el.offsetHeight || 120);
    const cw = Math.max(480, ...rs.map(r => r.el.offsetWidth || 0));
    const total = hs.reduce((s, h) => s + h + gap, -gap);
    const k = Math.min(1, (H * 0.9) / total);                              // shrink the column to fit the screen, never overlap
    const x = W - (cw * k) / 2 - 40;
    let y = Math.max(16, (H - total * k) / 2);
    rs.forEach((r, i) => {
      r.scale = k; r.x = x; r.y = y + (hs[i] * k) / 2; y += (hs[i] + gap) * k;
      r.el.classList.add("alfred-option");
      if (!r.alfredLaid) { r.alfredLaid = true; r.anim = { k: "in", t: 0 }; r.el.style.opacity = "0.05"; }
    });
  }, 250);
  window.__alfredTap = function (c) {                                      // quick pinch-tap or mouse click on a card
    const n = numOf(c);
    if (n < 0 || leaving(c) || (window.__alfredPick && Date.now() - window.__alfredPick.id < 800)) return;
    window.__alfredPick = { n, title: c.def.title, id: Date.now() };
    opts().forEach(o => {
      if (o === c && n > 0) {
        o.el.classList.add("picked");
        const p = o.el.querySelector("p"); if (p) p.textContent = "Selected - downloading...";
      } else killItem(o);
    });
  };
  document.addEventListener("click", (e) => {
    const el = e.target && e.target.closest && e.target.closest(".card");
    const it = el && items.find(i => i.el === el);
    if (it) window.__alfredTap(it);
  });
})();
"""

# Exact upstream text -> the same text plus Alfred's hooks. Anything not found is skipped (picking by voice still works).
FEATURES = [
    ("  const st = {\n    cursors:", "  const st = {\n    picked: window.__alfredPick || null,\n    cursors:"),
    # a command naming an option card that is already gone must not fall back to "the last item" (that was your prop)
    ("    if (f) return f;\n  }\n  return items.find(i => i.grabbedBy.length)",
     "    if (f) return f;\n    if (/^(\\d{1,2}\\. |None of these)/.test(title)) return null;\n  }\n  return items.find(i => i.grabbedBy.length)"),
    ("      if (tMs < 300 && tTrav < 26) openPanel(c);\n    }\n",
     "      if (tMs < 300 && tTrav < 26) openPanel(c);\n    }\n"
     "    if (c.type === \"card\" && !c.def.file && !pullFresh && window.__alfredTap) {      // Alfred: option cards\n"
     "      const aMs = performance.now() - (cur.grabT || 0);\n"
     "      const aTrav = Math.hypot(cur.x - (c.tapX || cur.x), cur.y - (c.tapY || cur.y));\n"
     "      if (aMs < 300 && aTrav < 26) window.__alfredTap(c);\n    }\n"),
    ("}\n</script>\n</body>", "}\n" + OPTIONS_JS + "</script>\n</body>"),
]

MODIFIED_NOTICE = ("<!-- Modified by Alfred: the visible product name and credit line on the loading screen are replaced; "
                   "everything else is the original stage.html. barehands, Copyright (C) 2026 Jared Rhodenizer, "
                   "AGPL-3.0-or-later (see the header above and LICENSE). Source: " + REPO_URL + " -->")


def brand_page(html: str) -> str:
    """Alfred's name on the board's loading screen, window title and toast. Strings that aren't found (the
    upstream page changed) are skipped, so a new barehands version can't break the board."""
    for old, new in BRANDING + FEATURES:
        html = html.replace(old, new)
    m = re.match(r"\s*<!doctype[^>]*>", html, re.IGNORECASE)
    cut = m.end() if m else 0
    return html[:cut] + "\n" + MODIFIED_NOTICE + html[cut:]
PROP_IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".webm"}
PROP_MODELS = {".glb", ".gltf"}
SW_MINIMIZE, SW_RESTORE = 6, 9

INTERFACE_TOOLS = [
    ("open_interface", "Open the full-screen hand-tracked 3D board (minimises Alfred; you can see it).", {}, []),
    ("close_interface", "Close the board and bring Alfred back.", {}, []),
    ("search_models", "Search free online 3D model sites, only after the user said yes to looking online. Results are remembered.",
     {"query": ("STRING", "what model to look for, e.g. 'ferrari' or 'oak chair'"),
      "agreed": ("BOOLEAN", "true only once the user has said yes to looking online"),
      "show": ("BOOLEAN", "put the results on the board as cards with previews (default true)")}, ["query"]),
    ("show_options", "Put the remembered search results back on the board with previews (or hide them); no new search.",
     {"show": ("BOOLEAN", "true = show (default), false = hide them")}, []),
    ("download_model", "Download one of the remembered search results by its number and show it; 0 = none of these.",
     {"number": ("INTEGER", "the result number the user picked, or 0 for none"),
      "keep_options": ("BOOLEAN", "leave the option cards on the board (default: they go away)")}, ["number"]),
    ("make_model", "Make a new 3D model from a description (Blender, about a minute) when none can be found.",
     {"description": ("STRING", "what to make, e.g. 'a wooden stool' or 'a toy robot'"),
      "name": ("STRING", "short file name, optional")}, ["description"]),
    ("board", "Put things on the open board, or look at it.",
     {"action": ("STRING", "look (what is on the board), props (list), show (a prop), remove (ONE item), card, explode, "
                           "assemble, clear (EVERYTHING on it), reset"),
      "name": ("STRING", "prop or item name, for show and remove"),
      "title": ("STRING", "card title"), "text": ("STRING", "card text")}, ["action"]),
]
# Photo to 3D (TripoSR): on since it has had real runs on the RTX 5050 (clean cut-outs and a photo with a background).
PHOTO_TO_MODEL = True
PHOTO_TOOL = ("photo_to_model", "Turn a picture into a 3D model on the GPU (a picture name, or camera for a snapshot now).",
              {"picture": ("STRING", "picture file name, or camera"), "name": ("STRING", "short name, optional")}, ["picture"])
if PHOTO_TO_MODEL:
    INTERFACE_TOOLS.append(PHOTO_TOOL)
INTERFACE_TOOL_NAMES = {n for n, *_ in INTERFACE_TOOLS} | {PHOTO_TOOL[0]}
INTERFACE_PROMPT = """

The board is a full-screen space where {user} moves 3D props and cards with their hands; when open you see it (camera plus \
props) as your screen share, and every board tool ends with what is on it now. Gestures: pinch (thumb and index) and drag \
moves; hold still ~1 s to rotate in 3D; two hands scale; clap clears; a quick pinch taps. Decide for yourself which tools to \
use. Read the board (board look) before acting on "this", "it" or "the list"; remove just the thing meant (board remove) and \
clear only when asked to clear everything; to see earlier search results again use show_options, not a new search or a text \
card; ask {user} before searching online unless they already asked you to; offer make_model when nothing fits."""
INTERFACE_PROMPT_PHOTO = " photo_to_model turns a picture or camera snapshot into a model."
if PHOTO_TO_MODEL:
    INTERFACE_PROMPT += INTERFACE_PROMPT_PHOTO


def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


NONE_TITLE = "None of these"
OPTIONS_DIR = ".options"                    # preview pictures of the current options; the dot keeps it out of the props list


class Board:
    def __init__(self, root: Path, props_dir: Path, port: int = 8794, ref: str = "eb23bed",
                 display=None, on_share=None, release_camera=None, restore_camera=None, ring_state=None,
                 on_action=None, max_faces: int = 150_000, max_download_mb: float = 120.0, http=None,
                 generate_model: str = "gemini-3.5-flash-lite", blender_path: str = "", api_key_env: str = "GEMINI_API_KEY", usage=None,
                 generator=None, on_notice=None, photo=None, find_picture=None, camera_frame=None, pause_gpu=None,
                 resume_gpu=None):
        self.root = Path(root)                       # interface/  (git-ignored)
        self.dir = self.root / "barehands"
        self.profile = self.root / "chrome-profile"
        self.props_dir = Path(props_dir)
        self.port = port
        self.ref = ref
        self.display = display                       # DisplayClient: its window is minimised too
        self.on_share = on_share or (lambda share: None)        # hands the board's ScreenShare to the app
        self.release_camera = release_camera or (lambda: None)
        self.restore_camera = restore_camera or (lambda: None)
        self.ring_state = ring_state or (lambda: "idle")
        self.on_action = on_action or (lambda text: None)
        self.on_notice = on_notice or (lambda text: None)       # tells Live something happened on the board (a card was picked)
        self.online = OnlineModels(self.props_dir, max_faces, max_download_mb, http)
        self._thumbs: dict[int, str] | None = None             # preview file names of the remembered options, once fetched
        self._last_post = 0.0                                  # when a command was last sent to the page
        self.generator = generator or BlenderGenerator(self.props_dir, generate_model, blender_path, api_key_env, usage)
        self.photo = photo or PhotoTo3D(self.root, self.props_dir, find_picture, camera_frame, pause_gpu, resume_gpu,
                                        on_notice=lambda text: self.on_notice(text))
        self.server: subprocess.Popen | None = None
        self.browser: subprocess.Popen | None = None
        self.is_open = False
        self.page = ORIGINAL_PAGE
        self._minimised: list[int] = []
        self._display_minimised = False
        self._stop = threading.Event()
        self._lock = threading.Lock()

    # ---- install and config ----------------------------------------------------------------

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def installed(self) -> bool:
        return (self.dir / "server.py").is_file()

    def install(self) -> None:
        """Download barehands on first use (code only; ~a few MB), pinned to a known commit."""
        if self.installed():
            return
        self.root.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--quiet", REPO_URL, str(self.dir)], check=True, timeout=300,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if self.ref:
            subprocess.run(["git", "-C", str(self.dir), "checkout", "--quiet", self.ref], check=True, timeout=60,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def write_page(self) -> str:
        """Write the Alfred-branded copy of the board page and return the file name to open."""
        src = self.dir / ORIGINAL_PAGE
        try:
            # bytes in, bytes out: line endings and every other character stay exactly as upstream wrote them
            (self.dir / PAGE).write_bytes(brand_page(src.read_bytes().decode("utf-8")).encode("utf-8"))
            exclude = self.dir / ".git" / "info" / "exclude"          # keep barehands' own git tree clean
            if exclude.parent.is_dir() and PAGE not in exclude.read_text(encoding="utf-8", errors="ignore"):
                with exclude.open("a", encoding="utf-8") as fh:
                    fh.write(f"\n{PAGE}\n")
            return PAGE
        except OSError:
            return ORIGINAL_PAGE

    def write_config(self) -> None:
        """Point the board at Alfred: its name, port and your props folder. Rewritten every time."""
        self.props_dir.mkdir(parents=True, exist_ok=True)
        write_samples(self.props_dir)                # three sample props, only into an empty folder
        cfg = {"name": "Alfred", "port": self.port,
               "orbs": [{"title": "Notes", "path": "sample-notes", "kind": "notes"},
                        {"title": "Props", "path": str(self.props_dir), "kind": "media"}]}
        (self.dir / "barehands.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        for model in (self.props_dir / "downloads").rglob("*") if (self.props_dir / "downloads").is_dir() else ():
            if model.suffix.lower() in PROP_MODELS and modernise_materials(model):       # models downloaded before this fix
                self.on_action(f"fixed the materials of {model.name}")
        (self.dir / "state").mkdir(exist_ok=True)

    # ---- processes and windows ---------------------------------------------------------------

    def _up(self) -> bool:
        try:
            return httpx.get(f"{self.url}/config", timeout=1).status_code == 200
        except httpx.HTTPError:
            return False

    def _start_server(self) -> None:
        if self._up():
            return
        self.server = subprocess.Popen([sys.executable, "server.py"], cwd=str(self.dir),
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for _ in range(100):
            if self._up():
                return
            time.sleep(0.1)
        raise RuntimeError("the board's server didn't start")

    @staticmethod
    def chrome_path() -> str | None:
        import os
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
            if base:
                p = Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"
                if p.is_file():
                    return str(p)
        return None

    def _launch_browser(self) -> None:
        chrome = self.chrome_path()
        if not chrome:
            raise RuntimeError("Google Chrome isn't installed; the board needs it for hand tracking")
        self.profile.mkdir(parents=True, exist_ok=True)
        # its own profile (never your browsing). The first time Chrome asks to allow the camera and then remembers it for
        # this page; the auto-accept flag is gone because it put an "unsupported command-line flag" warning bar on screen
        self.browser = subprocess.Popen([chrome, f"--app={self.url}/{self.page}", "--start-fullscreen",
                                         f"--user-data-dir={self.profile}", "--no-first-run", "--no-default-browser-check"])

    @staticmethod
    def _find_window(timeout: float = 20.0) -> tuple[int, str] | None:
        from ..app.screen import list_windows
        end = time.time() + timeout
        while time.time() < end:
            for w in list_windows(exclude_titles=()):
                if w.title.lower().startswith(WINDOW_TITLES):
                    return w.hwnd, w.title
            time.sleep(0.4)
        return None

    def _minimise_alfred(self) -> None:
        import win32gui
        self._minimised = []
        hwnd = win32gui.FindWindow(None, "Alfred")
        if hwnd and win32gui.IsWindowVisible(hwnd) and not win32gui.IsIconic(hwnd):
            ctypes.windll.user32.ShowWindowAsync(hwnd, SW_MINIMIZE)
            self._minimised.append(hwnd)
        self._display_minimised = False
        if self.display is not None and self.display._alive():
            try:
                self.display.cmd("window", op="minimize")
                self._display_minimised = True
            except Exception:
                pass

    def _restore_alfred(self) -> None:
        for hwnd in self._minimised:
            ctypes.windll.user32.ShowWindowAsync(hwnd, SW_RESTORE)
        self._minimised = []
        if self._display_minimised and self.display is not None:
            try:
                self.display.cmd("window", op="restore")
            except Exception:
                pass
        self._display_minimised = False

    # ---- open and close ----------------------------------------------------------------------

    def open(self) -> str:
        with self._lock:
            if self.is_open:
                return "The board is already open."
            fresh = not self.installed()
            try:
                self.install()
            except (subprocess.SubprocessError, OSError) as e:
                return f"I couldn't download the board software: {e}"
            self.write_config()
            self.page = self.write_page()
            self.release_camera()                    # Chrome needs the webcam for hand tracking
            try:
                self._start_server()
                self._launch_browser()
            except RuntimeError as e:
                self.restore_camera()
                self._stop_processes()
                return str(e)
            found = self._find_window()
            self._minimise_alfred()
            self.is_open = True
            self._stop.clear()
            threading.Thread(target=self._ring_loop, daemon=True, name="board-ring").start()
            threading.Thread(target=self._watch_picks, daemon=True, name="board-picks").start()
            if found is None:
                self.on_action("board opened (window not found to share)")
                return "The board is open, but I couldn't find its window to share, so I can't see it yet."
            from ..app.screen import ScreenShare
            share = ScreenShare(found[0], found[1])
            share.label = "board"
            self.on_share(share)
            self.on_action("opened the interface board")
            return ("Board open and shared with me (sharing: board). If Chrome asks to use the camera, click Allow "
                    "(only the first time); pinch to grab, two hands to scale." + (" First run: downloaded the board software." if fresh else ""))

    def close(self) -> str:
        with self._lock:
            if not self.is_open:
                return "The board isn't open."
            self.is_open = False
            self._stop.set()
            self.on_share(None)
            self._stop_processes()
            self._restore_alfred()
            self.restore_camera()
            self.on_action("closed the interface board")
            return "Board closed; Alfred is back."

    def _stop_processes(self) -> None:
        for p in (self.browser, self.server):
            if p is not None and p.poll() is None:
                p.terminate()
        self.browser = self.server = None

    # ---- the ring (Alfred's face on the board) --------------------------------------------------

    def _ring_loop(self) -> None:
        last = None
        while not self._stop.wait(0.3):
            try:
                s = self.ring_state()
                if s != last:
                    (self.dir / "state" / "state").write_text(s, encoding="utf-8")
                    last = s
            except Exception:
                pass

    # ---- commands -----------------------------------------------------------------------------

    def _post(self, cmd: dict) -> bool:
        self._last_post = time.time()
        r = httpx.post(f"{self.url}/cmd", content=json.dumps(cmd), timeout=5,
                       headers={"Content-Type": "application/json"})
        return r.status_code == 204

    def props(self) -> list[str]:
        """Prop files (relative paths) in the props folder."""
        def walk(node):
            out = list(node.get("items", []))
            for d in node.get("dirs", []):
                out += walk(d)
            return out
        tree = httpx.get(f"{self.url}/props", timeout=5).json()
        return walk(tree)

    def find_prop(self, name: str) -> str | None:
        """The prop a spoken name means ('engine v8' -> models/Engine_V8.glb): case, spaces and _ - . don't matter."""
        names = self.props()
        q = _squash(name)
        if not q:
            return None
        exact = [p for p in names if _squash(Path(p).stem) == q or _squash(Path(p).name) == q]
        part = [p for p in names if q in _squash(p)]
        words = [w for w in re.findall(r"[a-z0-9]+", (name or "").lower()) if len(w) > 1]
        every = [p for p in names if words and all(w in _squash(p) for w in words)]
        return (exact or part or every or [None])[0]

    # ---- what is on the board: state the model can read ------------------------------------------------------

    SETTLE_MIN_S = 0.3            # the page takes a command on its next heartbeat; its state lags a moment behind
    SETTLE_MAX_S = 1.8            # things arriving fade in and things leaving fade out; wait for that to finish, at most this long

    def _read_items(self) -> list[dict] | None:
        try:
            return httpx.get(f"{self.url}/state", timeout=2).json().get("items", [])
        except (httpx.HTTPError, ValueError, AttributeError):
            return None

    def _board_items(self, settle: bool = True) -> list[dict] | None:
        """The things on the open board, from the page's own heartbeat; None when the board is closed or can't be read.
        Right after a command the page's state is behind (and fading things still count), so wait until it has settled:
        otherwise the model is told the old picture ('removed', and still listed)."""
        if not self.is_open:
            return None
        raw = self._read_items()
        if raw is not None and settle and time.time() - self._last_post < 3.0:
            time.sleep(max(0.0, self._last_post + self.SETTLE_MIN_S - time.time()))
            deadline, prev = time.time() + self.SETTLE_MAX_S, None
            while True:
                raw = self._read_items()
                if raw is None:
                    break
                steady = all(float(i.get("op", 1)) >= 0.95 for i in raw)
                snap = [(i.get("type"), i.get("title"), i.get("src")) for i in raw]
                if (steady and snap == prev) or time.time() > deadline:
                    raw = [i for i in raw if float(i.get("op", 1)) >= 0.5]       # past the deadline: leave out the fading ones
                    break
                prev = snap
                time.sleep(0.15)
        if raw is None:
            return None
        out = []
        for i in raw:
            kind = i.get("type")
            if kind in ("widget", "orb", "panel", "browser"):      # the ring, its menu and open notes aren't things to talk about
                continue
            src, title = i.get("src") or "", i.get("title") or ""
            label = title or (Path(src).stem.replace("-", " ").replace("_", " ") if src else str(kind))
            out.append({"kind": kind, "label": label, "key": src or title, "grabbed": bool(i.get("g")),
                        "option": bool(re.match(r"^\d{1,2}\. ", title)) or title == NONE_TITLE})
        return out

    def status(self) -> str:
        """One readable line: what is on the board, and which search options are remembered (and whether they are showing)."""
        items = self._board_items()
        if not self.is_open:
            parts = ["The board is closed."]
        elif items is None:
            parts = ["The board is open (I can't read what is on it right now)."]
        else:
            things = [f"{i['label']} ({i['kind']})" for i in items if not i["option"]]
            parts = ["On the board: " + (", ".join(things) if things else "nothing") + "."]
        if self.online.results:
            showing = bool(items) and any(i["option"] for i in items)
            where = "on the board now" if showing else "not on the board (show_options puts them back)"
            parts.append(f"Search options for {self.online.last_query!r}, {where}: "
                         + "; ".join(f"{r.n}. {r.title}" for r in self.online.results) + ".")
        return " ".join(parts)

    # ---- online models: search, remembered options, download -----------------------------------------------

    def search_models(self, query: str, agreed: bool = False, show: bool = True) -> str:
        """Search the free model sites. The results are remembered; with the board open they go up as cards (unless show=False)."""
        if not agreed:
            return (f"Not searched yet: ask the user first, e.g. \"There is no {query} in your props; shall I look online?\" "
                    "and call search_models again with agreed=true after their yes.")
        self._dismiss_options()
        out = self.online.search(query)
        self._thumbs = None
        if self.is_open and self.online.results and show:
            self._post_options()
            out += "\nThey are on the board: the user can tap one, say its number, or say none."
        return out

    def _post_options(self) -> None:
        """Put the remembered options on the board as cards with their previews (fetched once, then reused)."""
        folder = self.props_dir / OPTIONS_DIR
        if self._thumbs is None or any(not (folder / name).is_file() for name in self._thumbs.values()):
            self._thumbs = self.online.fetch_thumbs(folder)
        try:
            for r in self.online.results:
                pic = f"{{{{img:/media/{OPTIONS_DIR}/{self._thumbs[r.n]}}}}} " if r.n in self._thumbs else ""
                self._post({"a": "add_card", "title": f"{r.n}. {r.title}", "body": pic + r.line().split(" - ", 1)[1]})
            self._post({"a": "add_card", "title": NONE_TITLE, "body": "Tap this, or say \"none\", to dismiss the options"})
        except httpx.HTTPError:
            pass

    def show_options(self, show: bool = True) -> str:
        """Bring the remembered search results back onto the board with previews (or hide them): no new search."""
        results = self.online.results
        if not results:
            return "There are no search results to show. Search first (and ask the user before searching online)."
        listing = "; ".join(f"{r.n}. {r.title}" for r in results)
        if not self.is_open:
            return f"The options are: {listing}. The board is closed; open the interface to see them with previews."
        if not show:
            self._dismiss_options()
            return "Hid the options from the board; I still remember them."
        present = {i["label"] for i in (self._board_items() or []) if i["option"]}
        if {f"{r.n}. {r.title}" for r in results} | {NONE_TITLE} <= present:
            return "The options are already on the board."
        self._dismiss_options()                                  # clear any stragglers so nothing appears twice
        self._post_options()
        return f"Put the {len(results)} options back on the board with previews: {listing}."

    def download_model(self, number: int, keep_options: bool = False) -> str:
        """Download remembered result `number` (0 = none of these) and show it. The option cards go away unless kept."""
        number = int(number)
        if number == 0:
            self._dismiss_options()
            return "Hid the options; nothing was downloaded. I still remember them (show_options brings them back)."
        rel, msg = self.online.download(number)
        if not keep_options:
            self._dismiss_options()
        if rel:
            self.on_action(f"downloaded {rel}")
            msg += " " + (self.command("show", name=rel) if self.is_open else "Open the interface to see it.")
        return msg

    def _dismiss_options(self) -> None:
        """Send the option cards away (the board's own 'ripped away' animation); harmless if they are already gone."""
        # only cards that are really there: the board treats a title it cannot find as "the last item" and would
        # rip away your prop (or the ring) instead
        items = self._board_items()
        if items is None:
            return
        for title in [i["label"] for i in items if i["option"]]:
            try:
                self._post({"a": "yank", "title": title})
            except httpx.HTTPError:
                return

    def remove(self, name: str = "") -> str:
        """Take ONE thing off the board: the one named, else the one being held, else the only one there."""
        items = self._board_items()
        if items is None:
            return "I can't read the board right now (is it open?)."
        things = [i for i in items if not i["option"]]
        q = _squash(name)
        if q:
            hits = [i for i in things if q in _squash(i["label"]) or q in _squash(i["key"])]
        else:
            hits = [i for i in things if i["grabbed"]] or (things if len(things) == 1 else [])
        if len({i["key"] or i["label"] for i in hits}) != 1:
            if hits:
                what = f"Several things match {name!r}"
            else:
                what = f"Nothing on the board matches {name!r}" if q else "I can't tell which one is meant"
            return f"{what}. On the board: " + (", ".join(i["label"] for i in things) or "nothing") + ". Say which one to remove."
        target = hits[0]
        self._post({"a": "yank", "title": target["key"] or target["label"]})
        self.on_action(f"removed {target['label']} from the board")
        return f"Removed {target['label']} from the board."
    def _watch_picks(self) -> None:
        """While the board is open: notice a card picked by pinch-tap or mouse click (the page reports it as `picked`)."""
        seen = None
        while not self._stop.wait(0.5):
            try:
                st = httpx.get(f"{self.url}/state", timeout=2).json()
            except (httpx.HTTPError, ValueError):
                continue
            pick = st.get("picked") if isinstance(st, dict) else None
            pid = int(pick["id"]) if isinstance(pick, dict) and "id" in pick else 0
            if seen is None:                       # whatever was picked before we started watching is old news
                seen = pid
                continue
            if pid > seen:
                seen = pid
                try:
                    self._on_pick(int(pick["n"]))
                except Exception as e:             # a failed download must not stop the watcher
                    self.on_notice(f"Picking that option failed: {e}")

    def _on_pick(self, n: int) -> None:
        if n == 0:
            self.on_notice("The user chose none of the options, so nothing was downloaded (I still remember them). "
                           "Ask what they would like instead.")
            return
        title = next((r.title for r in self.online.results if r.n == n), f"option {n}")
        self.on_notice(f"The user tapped option {n} ({title}) on the board; downloading it now.")
        msg = self.download_model(n)
        self.on_notice(msg)
    def make_model(self, description: str, name: str = "") -> str:
        """Make a model with Blender; shown on the board straight away when it is open."""
        rel, msg = self.generator.make(description, name)
        if rel:
            self.on_action(f"made model {rel}")
            msg += " " + (self.command("show", name=rel) if self.is_open else "Open the interface to see it.")
        return msg

    def photo_to_model(self, picture: str, name: str = "") -> str:
        """A picture (or camera snapshot) to a 3D model with TripoSR; shown on the board straight away when it is open."""
        rel, msg = self.photo.make(picture, name)
        if rel:
            self.on_action(f"made model from a picture {rel}")
            msg += " " + (self.command("show", name=rel) if self.is_open else "Open the interface to see it.")
        return msg

    def command(self, action: str, name: str = "", title: str = "", text: str = "") -> str:
        if not self.is_open:
            return "The board isn't open. Open it first."
        action = action.lower().strip()
        if action == "props":
            items = self.props()
            return ("Props: " + ", ".join(items[:40])) if items else f"No props yet; drop .glb/.gltf models or pictures in {self.props_dir}."
        if action == "look":
            return self.status()
        if action == "remove":
            return self.remove(name or title)
        if action == "show":
            rel = self.find_prop(name)
            if not rel:
                return (f"I couldn't find a prop called {name!r}. Use action props to list them, or ask whether to look "
                    "online for it (search_models).")
            kind = "hand" if Path(rel).suffix.lower() in PROP_MODELS else "add_img"
            ok = self._post({"a": kind, "src": rel})
            self.on_action(f"board: showed {rel}")
            return f"Showing {rel} on the board." if ok else f"The board refused {rel}."
        if action == "card":
            ok = self._post({"a": "add_card", "title": title or "Alfred", "body": text})
            return "Card added." if ok else "The board refused the card."
        if action in ("explode", "assemble", "clear", "reset"):
            ok = self._post({"a": action})
            label = {"clear": "cleared everything (the ring too; reset brings it back)"}.get(action, action)
            return f"Board: {label}." if ok else f"The board refused {action}."
        return f"unknown board action {action}"


def call_interface_tool(board: Board | None, name: str, args: dict) -> str:
    if board is None:
        return "The board isn't available in this session."
    try:
        if name == "open_interface":
            return board.open()
        if name == "close_interface":
            return board.close()
        if name == "search_models":
            out = board.search_models(str(args.get("query", "")), bool(args.get("agreed", False)), bool(args.get("show", True)))
        elif name == "show_options":
            out = board.show_options(bool(args.get("show", True)))
        elif name == "photo_to_model":
            out = board.photo_to_model(str(args.get("picture", "")), str(args.get("name", "")))
        elif name == "make_model":
            out = board.make_model(str(args.get("description", "")), str(args.get("name", "")))
        elif name == "download_model":
            out = board.download_model(int(args.get("number", 0)), bool(args.get("keep_options", False)))
        else:
            out = board.command(**{k: str(v) for k, v in args.items() if k in ("action", "name", "title", "text")})
            if str(args.get("action", "")).lower() in ("look", "props"):
                return out
        return f"{out}\n[{board.status()}]"                 # every tool answer ends with what is on the board now
    except Exception as e:
        return f"{name} failed: {e}"
