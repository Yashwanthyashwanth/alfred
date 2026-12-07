# Files & programs, and screen handover

Alfred can read, search and (if allowed) edit files and run programs in folders you share, and can
see and control a shared window or the whole screen.

| Action | Voice | App |
| --- | --- | --- |
| Share folders | — | Files & programs → add folders, **Alfred can use my folders** |
| Allow edits / runs | — | **Alfred can edit files** / **run programs** (off by default) |
| Approve | — | Pop-up shows the diff or the exact command: Approve / Deny |
| Ask | "What's in my Projects folder?", "fix the typo in notes.txt", "run the tests" | Typed chat (Gemini) |
| Share screen | — | Screen handover → **Share with Alfred** (asks which window every time) |
| Let Alfred control | "Click the search box", "type hello" | **Let Alfred control mouse & keyboard** + confirm |
| Emergency stop | — | Slam the mouse into the top-left corner, or switch control off |

Safety rules (code-enforced, tested): only shared folders (after resolving `..` and links); `.env`
files and other secret stores (`.ssh`, keys, credentials) are never listed by content, read, written,
searched, typed or passed to a command; their values are scrubbed from every tool result; child
processes get no API-key environment variables. Windows showing a `.env` file, or titles in
`screen.blocked_titles`, are refused, blacked out or blanked. Blacking out follows what is really on screen: the
part of such a window that shows (found by hit-testing 16 px cells, with one cell of margin) is blacked out, and a protected
window hidden behind other windows leaves the picture alone. (It used to black out the whole rectangle of any such window,
even a hidden one, which put a black band over every screenshot and recording.) Tested with a real on-screen window: fully
visible = 100% black, half covered = black only where it shows, closed = nothing. Alfred's own photos, videos and history
are readable (not writable).
