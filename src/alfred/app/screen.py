"""Screen handover: share one window or the whole screen with Alfred, and let it act.

Hard rule: Alfred never sees a .env file. Any window whose title names a .env file (.env,
.env.local, prod.env, ...) is refused when picked, blacked out of full-screen captures, and
blanks a shared window the moment it switches to one. Control actions are refused while such
a window is in front, and Alfred can't type text that mentions .env.
"""

from __future__ import annotations

import ctypes
import re
import threading
import time
from dataclasses import dataclass

import numpy as np

ENV_RE = re.compile(r"(^|[\s\\/\[\(\-:•●|])[\w.-]*\.env(\.[\w-]+)?\b|\.env\b", re.IGNORECASE)


def is_blocked_title(title: str) -> bool:
    return bool(ENV_RE.search(title or ""))


def text_mentions_env(text: str) -> bool:
    return bool(re.search(r"\.env\b", text or "", re.IGNORECASE))


_dpi_done = False


def _dpi_aware() -> None:
    """Make window rects and mouse coordinates use real pixels on scaled displays."""
    global _dpi_done
    if not _dpi_done:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
        _dpi_done = True


@dataclass
class Window:
    hwnd: int
    title: str
    rect: tuple[int, int, int, int]  # left, top, right, bottom

    @property
    def blocked(self) -> bool:
        return is_blocked_title(self.title)


def list_windows(exclude_titles: tuple[str, ...] = ("Alfred",)) -> list[Window]:
    import win32gui
    _dpi_aware()
    out: list[Window] = []

    def cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
            return
        title = win32gui.GetWindowText(hwnd).strip()
        if not title or title in exclude_titles or title in ("Program Manager", "Windows Input Experience"):
            return
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        if r - l < 120 or b - t < 80:
            return
        out.append(Window(hwnd, title, (l, t, r, b)))

    win32gui.EnumWindows(cb, None)
    return out


def foreground_title() -> str:
    import win32gui
    return win32gui.GetWindowText(win32gui.GetForegroundWindow())


# ---- which part of a protected window is really on screen -----------------------------------------------------------
# Blacking out a protected window by its whole rectangle painted a band over everything whenever such a window existed at
# all, even completely hidden behind other windows (a ".env - Visual Studio Code" in the background blacked out 1,149 of
# 1,200 rows of every screenshot and recording). Only the part that is actually showing needs hiding.

CELL = 16                  # px; the blackout works in cells this size, with one cell of margin around the visible part


def _root_owner_at(x: int, y: int) -> int:
    """The top-level window (or the owner of a popup/menu) that is really visible at this screen point; 0 if none."""
    import win32con
    import win32gui
    try:
        h = win32gui.WindowFromPoint((int(x), int(y)))
        return win32gui.GetAncestor(h, win32con.GA_ROOTOWNER) if h else 0
    except Exception:
        return 0


def visible_cells(hwnd: int, rect: tuple[int, int, int, int], bounds: tuple[int, int, int, int], root_at=_root_owner_at,
                  cell: int = CELL) -> set[tuple[int, int]]:
    """Cells (screen x // cell, y // cell) where window `hwnd` is what you see, plus a margin of one cell. Empty when the window
    is hidden. A quick look comes first (its border every 8 px, its inside every 48 px), so a hidden window costs little and a
    thin visible strip along an edge is still found; only a window that shows up gets the full cell-by-cell look."""
    l, t, r, b = rect
    bl, bt, br, bb = bounds
    l, t, r, b = max(l, bl), max(t, bt), min(r, br), min(b, bb)
    if r - l < 2 or b - t < 2:
        return set()
    probes = [(x, y) for x in range(l, r, 8) for y in (t + 1, b - 2)] + [(x, y) for y in range(t, b, 8) for x in (l + 1, r - 2)]
    probes += [(x, y) for x in range(l + 24, r, 48) for y in range(t + 24, b, 48)]
    seen = {(x // cell, y // cell) for x, y in probes if root_at(x, y) == hwnd}
    if not seen:
        return set()
    for cy in range(t // cell, (b - 1) // cell + 1):
        for cx in range(l // cell, (r - 1) // cell + 1):
            px, py = min(max(cx * cell + cell // 2, l), r - 1), min(max(cy * cell + cell // 2, t), b - 1)
            if root_at(px, py) == hwnd:
                seen.add((cx, cy))
    return {(cx + dx, cy + dy) for cx, cy in seen for dx in (-1, 0, 1) for dy in (-1, 0, 1)}


class ScreenShare:
    """`hwnd=None` shares the whole primary screen."""

    def __init__(self, hwnd: int | None = None, title: str = "Entire screen", extra_blocked=None):
        _dpi_aware()
        self.extra_blocked = extra_blocked or (lambda title: False)
        if hwnd is not None and self._blocked(title):
            raise PermissionError("Alfred is not allowed to see that window")
        self.hwnd = hwnd
        self.title = title
        self._local = threading.local()
        self.label = ""                                        # shown instead of the window title (e.g. "board")
        self.cache_s = 0.0          # a recording may reuse "which cells of a protected window show" for this long (screenshots never do)
        self._cells: dict[int, tuple[float, tuple, tuple, set]] = {}
        self.region: tuple[int, int, int, int] | None = None  # last captured area, screen px
        self.hidden_reason: str | None = None

    def _blocked(self, title: str) -> bool:
        return is_blocked_title(title) or bool(self.extra_blocked(title))

    def _mss(self):
        import mss
        if not hasattr(self._local, "sct"):
            self._local.sct = mss.mss()
        return self._local.sct

    def _black_out_env_windows(self, img: np.ndarray, left: int, top: int) -> None:
        """Black out the visible part of every protected window (.env, blocked titles). A protected window hidden behind
        others costs nothing and leaves the picture alone."""
        blocked = [w for w in list_windows(exclude_titles=()) if self._blocked(w.title)]
        if not blocked:
            return
        bounds = (left, top, left + img.shape[1], top + img.shape[0])
        now = time.time()
        for w in blocked:
            cached = self._cells.get(w.hwnd)
            if cached and self.cache_s and now - cached[0] < self.cache_s and cached[1] == w.rect and cached[2] == bounds:
                cells = cached[3]
            else:
                cells = visible_cells(w.hwnd, w.rect, bounds)
                self._cells[w.hwnd] = (now, w.rect, bounds, cells)
            for cy in sorted({c[1] for c in cells}):
                xs = sorted(c[0] for c in cells if c[1] == cy)
                start = prev = xs[0]
                for cx in xs[1:] + [None]:                                   # one slice per run of neighbouring cells
                    if cx is not None and cx == prev + 1:
                        prev = cx
                        continue
                    x0, x1 = max(0, start * CELL - left), min(img.shape[1], (prev + 1) * CELL - left)
                    y0, y1 = max(0, cy * CELL - top), min(img.shape[0], (cy + 1) * CELL - top)
                    if x1 > x0 and y1 > y0:
                        img[y0:y1, x0:x1] = 0
                    start = prev = cx if cx is not None else 0

    def frame(self) -> np.ndarray | None:
        """BGR image of the shared area, with anything .env removed."""
        import win32gui
        sct = self._mss()
        if self.hwnd is None:
            mon = sct.monitors[1]
            box = (mon["left"], mon["top"], mon["left"] + mon["width"], mon["top"] + mon["height"])
        else:
            if not win32gui.IsWindow(self.hwnd):
                self.hidden_reason = "the shared window was closed"
                return None
            if win32gui.IsIconic(self.hwnd):
                self.hidden_reason = "the shared window is minimised"
                return None
            title = win32gui.GetWindowText(self.hwnd)
            self.title = title or self.title
            if self._blocked(title):
                self.hidden_reason = "hidden: the shared window is showing a .env file or another blocked window"
                return None
            box = win32gui.GetWindowRect(self.hwnd)
        l, t, r, b = box
        if r - l < 10 or b - t < 10:
            return None
        shot = np.asarray(sct.grab({"left": l, "top": t, "width": r - l, "height": b - t}))
        img = np.ascontiguousarray(shot[:, :, :3])
        self._black_out_env_windows(img, l, t)
        self.region = (l, t, r, b)
        self.hidden_reason = None
        return img

    def jpeg(self, max_side: int = 1280, quality: int = 70) -> bytes | None:
        import cv2
        img = self.frame()
        if img is None:
            return None
        h, w = img.shape[:2]
        s = max_side / max(h, w)
        if s < 1:
            img = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
        return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()


class Controller:
    """Mouse and keyboard for Alfred. Coordinates are 0-1000 on the shared image.

    Off unless `enabled`. Safety: refuses while a .env window is in front, refuses typing
    that mentions .env, and pyautogui's fail-safe stops everything if the mouse is slammed
    into the top-left corner of the screen.
    """

    KEY_ALIASES = {"control": "ctrl", "cmd": "win", "windows": "win", "return": "enter",
                   "escape": "esc", "del": "delete"}

    def __init__(self, share: ScreenShare):
        import pyautogui
        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.05
        self.pg = pyautogui
        self.share = share
        self.enabled = False
        self.on_action = lambda text: None

    def _check(self) -> str | None:
        if not self.enabled:
            return "Control is off. Ask Yashwanth to switch on 'Let Alfred control'."
        if is_blocked_title(foreground_title()):
            return "Refused: a .env file is in front. I never touch .env files."
        if self.share.region is None:
            return "Nothing is shared yet."
        return None

    def _to_screen(self, x: float, y: float) -> tuple[int, int]:
        l, t, r, b = self.share.region
        x = min(max(float(x), 0), 1000)
        y = min(max(float(y), 0), 1000)
        return int(l + x / 1000 * (r - l)), int(t + y / 1000 * (b - t))

    def click(self, x: float, y: float, button: str = "left", double: bool = False) -> str:
        if err := self._check():
            return err
        if self.share.hwnd is not None:
            import win32gui
            try:
                win32gui.SetForegroundWindow(self.share.hwnd)
            except Exception:
                pass
        sx, sy = self._to_screen(x, y)
        self.pg.click(sx, sy, clicks=2 if double else 1, button=button)
        self.on_action(f"{'double-' if double else ''}{button} click at ({sx}, {sy})")
        time.sleep(0.3)
        return f"clicked at screen ({sx}, {sy}); now in front: {foreground_title()!r}"

    def type_text(self, text: str, enter: bool = False) -> str:
        if err := self._check():
            return err
        if text_mentions_env(text):
            return "Refused: I never open or type .env files."
        self.pg.write(text, interval=0.01) if text.isascii() else self._paste(text)
        if enter:
            self.pg.press("enter")
        self.on_action(f"typed {text[:40]!r}{' + Enter' if enter else ''}")
        return "typed"

    def _paste(self, text: str) -> None:
        import win32clipboard
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardText(text, win32clipboard.CF_UNICODETEXT)
        finally:
            win32clipboard.CloseClipboard()
        self.pg.hotkey("ctrl", "v")

    def press_keys(self, keys: str) -> str:
        if err := self._check():
            return err
        parts = [self.KEY_ALIASES.get(k.strip().lower(), k.strip().lower())
                 for k in re.split(r"[+ ]+", keys) if k.strip()]
        if not parts:
            return "no keys"
        self.pg.hotkey(*parts)
        self.on_action(f"pressed {'+'.join(parts)}")
        time.sleep(0.2)
        return f"pressed {'+'.join(parts)}; now in front: {foreground_title()!r}"

    def scroll(self, direction: str = "down", amount: int = 5, x: float | None = None,
               y: float | None = None) -> str:
        if err := self._check():
            return err
        if x is not None and y is not None:
            self.pg.moveTo(*self._to_screen(x, y))
        clicks = int(amount) * 100
        self.pg.scroll(-clicks if direction == "down" else clicks)
        self.on_action(f"scrolled {direction}")
        return f"scrolled {direction}"
