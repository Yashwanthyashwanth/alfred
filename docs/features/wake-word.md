# Wake word and start at login

Say "Alfred" and a Live conversation starts; it goes back to sleep after about 30 seconds of quiet.
Listening costs almost nothing and sends nothing anywhere until the name is heard.

| Action | Voice | App |
| --- | --- | --- |
| Wake | "Alfred", or "Alfred, play some music" (the rest is passed on) | — |
| Turn listening off/on | — | Talk tab → **Wake word "Alfred"** |
| Start at login | — | Talk tab → **Start Alfred when I log in** |

How it works (`live/wake.py`): stage 1 is WebRTC voice-activity detection on 30 ms frames (well under
1% of a core). Stage 2 runs only on short phrases (under 6 s): faster-whisper `tiny` on the CPU,
int8, about 0.5 s per phrase, prompted with "Alfred," and matched against English and Kannada
spellings. While Live is running the listener pauses. The header shows **Listening for "Alfred"**.

Start at login adds `Alfred.lnk` to the Windows Startup folder, running the launcher hidden with the
app minimised (`alfred app --minimized`); switching it off deletes the shortcut.

Settings: `wake.enabled`. Privacy: fully local until woken. Manual check: say "Alfred" from across
the room; say an ordinary sentence and confirm nothing happens.
