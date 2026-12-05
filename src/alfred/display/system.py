"""Laptop volume and screen brightness (Windows)."""

from __future__ import annotations


def _endpoint():
    import comtypes
    from pycaw.pycaw import AudioUtilities
    try:
        comtypes.CoInitialize()
    except OSError:
        pass
    return AudioUtilities.GetSpeakers().EndpointVolume


def get_volume() -> tuple[int, bool]:
    ep = _endpoint()
    return round(ep.GetMasterVolumeLevelScalar() * 100), bool(ep.GetMute())


def set_volume(level: int | None = None, change: int | None = None, mute: bool | None = None) -> str:
    ep = _endpoint()
    cur = round(ep.GetMasterVolumeLevelScalar() * 100)
    if mute is not None:
        ep.SetMute(1 if mute else 0, None)
    if level is not None or change is not None:
        new = level if level is not None else cur + int(change)
        new = max(0, min(100, int(new)))
        ep.SetMasterVolumeLevelScalar(new / 100, None)
        if mute is None and new > 0:
            ep.SetMute(0, None)
        cur = new
    vol, muted = get_volume()
    return f"volume {vol}%" + (" (muted)" if muted else "")


def get_brightness() -> int | None:
    import screen_brightness_control as sbc
    try:
        return int(sbc.get_brightness(display=0)[0])
    except Exception:
        return None


def set_brightness(level: int | None = None, change: int | None = None) -> str:
    import screen_brightness_control as sbc
    cur = get_brightness()
    if cur is None:
        return "Brightness can't be changed on this screen (external monitors often don't allow it)."
    new = level if level is not None else cur + int(change or 0)
    new = max(5, min(100, int(new)))   # never black out the screen completely
    sbc.set_brightness(new, display=0)
    return f"brightness {get_brightness()}%"
