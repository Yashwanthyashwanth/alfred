"""Start Alfred when Yashwanth logs in: a shortcut in the Windows Startup folder.

The shortcut runs the usual launcher (so it still auto-updates) hidden, with the app window
minimised and the wake word listening. Switched on and off from the app.
"""

from __future__ import annotations

import os
from pathlib import Path

LAUNCHER = Path.home() / ".alfred" / "alfred.ps1"


def _startup_dir() -> Path:
    return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / \
        "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def shortcut_path() -> Path:
    return _startup_dir() / "Alfred.lnk"


def is_enabled() -> bool:
    return shortcut_path().exists()


def enable() -> str:
    import win32com.client
    lnk = shortcut_path()
    lnk.parent.mkdir(parents=True, exist_ok=True)
    sh = win32com.client.Dispatch("WScript.Shell").CreateShortcut(str(lnk))
    sh.TargetPath = "powershell.exe"
    sh.Arguments = (f'-NoLogo -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass '
                    f'-File "{LAUNCHER}" app --minimized')
    sh.WorkingDirectory = str(Path.home())
    sh.WindowStyle = 7          # minimised
    sh.Description = "Start Alfred (listening for the wake word)"
    sh.Save()
    return "Alfred will start minimised, listening for its name, when you log in."


def disable() -> str:
    shortcut_path().unlink(missing_ok=True)
    return "Alfred won't start at login any more."
