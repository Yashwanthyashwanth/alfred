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
        for w in list_windows(exclude_titles=()):
            if self._blocked(w.title):
                l, t, r, b = w.rect
                x0, y0 = max(0, l - left), max(0, t - top)
                x1, y1 = min(img.shape[1], r - left), min(img.shape[0], b - top)
                if x1 > x0 and y1 > y0:
                    img[y0:y1, x0:x1] = 0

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
