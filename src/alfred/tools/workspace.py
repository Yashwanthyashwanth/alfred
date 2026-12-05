"""Files and programs for Alfred, inside folders the user allows.

Rules, enforced here and not left to the model:

* Only paths inside an allowed folder (after resolving `..` and links) are touched.
* .env files are never listed by content, read, written, searched or passed to a command,
  and anything that looks like a secret from them is scrubbed out of every tool result.
  Other obvious secret stores (.ssh, private keys, credential files) get the same treatment.
* Editing and running are off until the user switches them on, and by default each edit or
  command is shown to the user and waits for Approve / Deny.
"""

from __future__ import annotations

import asyncio
import difflib
import fnmatch
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

MAX_READ = 20_000
MAX_OUTPUT = 8_000
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".python", ".mypy_cache",
             ".pytest_cache", "dist", "build", "AppData"}

_SECRET_NAME_RE = re.compile(
    r"(^|[\\/])(\.env(\.[\w-]+)?|[\w.-]+\.env|\.ssh|id_(rsa|dsa|ecdsa|ed25519)(\.pub)?|"
    r"[\w.-]*\.(pem|key|pfx|p12)|credentials(\.json)?|\.netrc|\.git-credentials)($|[\\/])",
    re.IGNORECASE)
_ENV_MENTION_RE = re.compile(r"\.env\b|\bid_rsa\b|\.ssh\b|\.git-credentials\b", re.IGNORECASE)


def is_secret_path(path: str | Path) -> bool:
    """True for .env files and other secret stores, anywhere in the path."""
    return bool(_SECRET_NAME_RE.search(str(path).replace("/", "\\")))


def mentions_secret(text: str) -> bool:
    return bool(_ENV_MENTION_RE.search(text or ""))


Approver = Callable[[str, str, str], Awaitable[bool]]   # (kind, title, detail) -> approved?


@dataclass
class Workspace:
    folders: list[Path] = field(default_factory=list)
    allow_edit: bool = False
    allow_run: bool = False
    ask_before_edit: bool = True
    ask_before_run: bool = True
    readonly_folders: list[Path] = field(default_factory=list)   # e.g. Alfred's own photos
    approver: Approver | None = None
    on_action: Callable[[str], None] = lambda text: None
    shell: str = "powershell"

    def __post_init__(self):
        self.folders = [Path(f).expanduser().resolve() for f in self.folders]
        self.readonly_folders = [Path(f).expanduser().resolve() for f in self.readonly_folders]
        self._secrets: set[str] = set()
        self._secrets_loaded_for: tuple = ()

    # ---- guards ---------------------------------------------------------------------

    def describe(self) -> str:
        """Plain-language summary of current permissions (told to Live when they change)."""
        can = ["read"] + (["edit"] if self.allow_edit else []) + (["run programs"] if self.allow_run else [])
        asks = [k for k, v in (("edits", self.allow_edit and self.ask_before_edit),
                               ("running programs", self.allow_run and self.ask_before_run)) if v]
        s = (f"You may {', '.join(can)} in: " + "; ".join(map(str, self.folders))
             if self.folders else "No folders are shared.")
        if asks:
            s += f". Ask for on-screen approval before {' and '.join(asks)}"
        if self.readonly_folders:
            s += ". You may also read (not change) your own photos/videos in: " + "; ".join(map(str, self.readonly_folders))
        return s + "."

    def _resolve(self, path: str, must_exist: bool = True, write: bool = False) -> Path:
        roots = self.folders + ([] if write else self.readonly_folders)
        if not roots:
            raise PermissionError("No folders are shared with Alfred yet.")
        raw = Path(os.path.expandvars(str(path))).expanduser()
        p = (raw if raw.is_absolute() else roots[0] / raw).resolve()
        if is_secret_path(p) or is_secret_path(raw):
            raise PermissionError("Refused: Alfred never touches .env files or other secret files.")
        if not any(p == f or f in p.parents for f in roots):
            raise PermissionError(f"Refused: {p} is outside the folders shared with Alfred.")
        if must_exist and not p.exists():
            raise FileNotFoundError(f"{p} does not exist")
        return p

    def _load_secrets(self) -> None:
        """Collect values from .env files under the shared folders, to scrub from output."""
        key = tuple(map(str, self.folders))
        if key == self._secrets_loaded_for:
            return
        vals: set[str] = set()
        for root in self.folders:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
                for fn in filenames:
                    if re.fullmatch(r"\.env(\.[\w-]+)?|[\w.-]+\.env", fn, re.I):
                        try:
                            for line in Path(dirpath, fn).read_text(encoding="utf-8",
                                                                     errors="ignore").splitlines():
                                m = re.match(r"\s*(?:export\s+)?[\w.-]+\s*=\s*(.+)", line)
                                if m:
                                    v = m.group(1).strip().strip("'\"")
                                    if len(v) >= 6:
                                        vals.add(v)
                        except OSError:
                            pass
        self._secrets = vals
        self._secrets_loaded_for = key

    def scrub(self, text: str) -> str:
        self._load_secrets()
        for v in sorted(self._secrets, key=len, reverse=True):
            text = text.replace(v, "[secret removed]")
        # generic API-key shapes, in case a secret lives somewhere else
        text = re.sub(r"\b(sk-[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{30,}|gh[pousr]_[A-Za-z0-9]{30,})\b",
                      "[secret removed]", text)
        return text

    async def _approve(self, kind: str, title: str, detail: str) -> bool:
        if self.approver is None:
            return False
        try:
            return await asyncio.wait_for(self.approver(kind, title, detail), timeout=180)
        except asyncio.TimeoutError:
            return False

    # ---- reading --------------------------------------------------------------------

    def list_folder(self, path: str = "", depth: int = 1) -> str:
        if not path:
            return ("Shared folders:\n" + "\n".join(f"  {f}" for f in self.folders)
                    + ("\nRead-only (Alfred's own media):\n" + "\n".join(f"  {f}" for f in self.readonly_folders)
                       if self.readonly_folders else ""))
        root = self._resolve(path)
        if root.is_file():
            return f"{root} is a file ({root.stat().st_size} bytes)"
        lines: list[str] = []
        depth = max(1, min(int(depth or 1), 4))

        def walk(d: Path, level: int):
            try:
                entries = sorted(d.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower()))
            except OSError as e:
                lines.append(f"{'  ' * level}(can't open: {e})")
                return
            for e in entries:
                if len(lines) >= 400:
                    return
                if e.is_dir() and e.name in SKIP_DIRS:
                    continue
                secret = is_secret_path(e)
                if e.is_dir():
                    lines.append(f"{'  ' * level}{e.name}/" + ("  (hidden)" if secret else ""))
                    if level + 1 < depth and not secret:
                        walk(e, level + 1)
                else:
                    size = "" if secret else f"  {e.stat().st_size:,} B"
                    lines.append(f"{'  ' * level}{e.name}{'  (secret, never read)' if secret else size}")

        walk(root, 0)
        self.on_action(f"listed {root}")
        return f"{root}\n" + "\n".join(lines or ["(empty)"])

    def read_file(self, path: str, start_line: int = 1, max_lines: int = 400) -> str:
        p = self._resolve(path)
        if p.is_dir():
            return self.list_folder(path)
        data = p.read_bytes()
        if b"\0" in data[:4096]:
            return f"{p} looks like a binary file ({len(data):,} bytes); not shown."
        lines = data.decode("utf-8", errors="replace").splitlines()
        s = max(1, int(start_line or 1))
        chunk = lines[s - 1: s - 1 + max(1, min(int(max_lines or 400), 2000))]
        body = "\n".join(f"{i:>5}  {ln}" for i, ln in enumerate(chunk, start=s))[:MAX_READ]
        self.on_action(f"read {p} (lines {s}-{s + len(chunk) - 1} of {len(lines)})")
        return self.scrub(f"{p}  ({len(lines)} lines)\n{body}")

    def search_files(self, pattern: str = "*", text: str = "", path: str = "") -> str:
        roots = [self._resolve(path)] if path else self.folders
        hits: list[str] = []
        for root in roots:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not is_secret_path(d)]
                for fn in filenames:
                    fp = Path(dirpath, fn)
                    if is_secret_path(fp) or not fnmatch.fnmatch(fn.lower(), pattern.lower()):
                        continue
                    if not text:
                        hits.append(str(fp))
                    else:
                        try:
                            if fp.stat().st_size > 2_000_000:
                                continue
                            for i, ln in enumerate(fp.read_text(encoding="utf-8", errors="ignore")
                                                   .splitlines(), 1):
                                if text.lower() in ln.lower():
                                    hits.append(f"{fp}:{i}: {ln.strip()[:200]}")
                                    if len(hits) >= 200:
                                        break
                        except OSError:
                            pass
                    if len(hits) >= 200:
                        break
        self.on_action(f"searched for {pattern!r}" + (f" containing {text!r}" if text else ""))
        return self.scrub("\n".join(hits) or "no matches")

    # ---- editing --------------------------------------------------------------------

    async def write_file(self, path: str, content: str = "", mode: str = "overwrite",
                         old_text: str = "", new_text: str = "") -> str:
        """mode: overwrite (create or replace the whole file), append, or replace (old_text ->
        new_text, which must match exactly once)."""
        if not self.allow_edit:
            return "Editing is off. Ask Yashwanth to switch on 'Alfred can edit files'."
        p = self._resolve(path, must_exist=(mode == "replace"), write=True)
        before = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
        if mode == "append":
            after = before + content
        elif mode == "replace":
            n = before.count(old_text)
            if not old_text or n != 1:
                return f"replace needs old_text that appears exactly once (found {n} times)"
            after = before.replace(old_text, new_text, 1)
        else:
            after = content
        diff = "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                            fromfile=str(p), tofile=str(p), n=2))[:6000]
        title = f"{'Create' if not p.exists() else 'Edit'} {p}"
        if self.ask_before_edit and not await self._approve("edit", title, diff or "(no change)"):
            self.on_action(f"edit denied: {p}")
            return "Yashwanth did not approve this edit. Nothing was changed."
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(after, encoding="utf-8")
        self.on_action(f"{'created' if not before else 'edited'} {p}")
        return f"saved {p} ({len(after.splitlines())} lines)"

    # ---- running --------------------------------------------------------------------

    async def run_command(self, command: str, cwd: str = "", timeout_s: int = 60) -> str:
        if not self.allow_run:
            return "Running programs is off. Ask Yashwanth to switch on 'Alfred can run programs'."
        if mentions_secret(command):
            return "Refused: Alfred never reads or passes along .env files or other secrets."
        wd = self._resolve(cwd) if cwd else self.folders[0]
        if wd.is_file():
            wd = wd.parent
        timeout_s = max(5, min(int(timeout_s or 60), 600))
        if self.ask_before_run and not await self._approve(
                "run", f"Run in {wd}", f"{command}\n\n(timeout {timeout_s} s)"):
            self.on_action(f"command denied: {command[:80]}")
            return "Yashwanth did not approve this command. Nothing was run."
        self.on_action(f"running: {command[:120]}")
        args = (["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command]
                if self.shell == "powershell" else ["cmd.exe", "/c", command])
        env = {k: v for k, v in os.environ.items()
               if not re.search(r"KEY|TOKEN|SECRET|PASSWORD", k, re.I)}  # no API keys to children
        # "python" means Alfred's own Python (this laptop has no system Python)
        env["PATH"] = os.path.dirname(sys.executable) + os.pathsep + env.get("PATH", "")

        def go():
            return subprocess.run(args, cwd=str(wd), capture_output=True, timeout=timeout_s,
                                  env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            r = await asyncio.to_thread(go)
            out = (r.stdout or b"").decode("utf-8", errors="replace")
            err = (r.stderr or b"").decode("utf-8", errors="replace")
            text = f"exit code {r.returncode}\n{out}" + (f"\n[stderr]\n{err}" if err.strip() else "")
        except subprocess.TimeoutExpired:
            text = f"timed out after {timeout_s} s"
        if len(text) > MAX_OUTPUT:
            text = text[:MAX_OUTPUT // 2] + "\n... (output cut) ...\n" + text[-MAX_OUTPUT // 2:]
        self.on_action(f"finished: {command[:80]} ({text.splitlines()[0]})")
        return self.scrub(text)

    async def start_program(self, path_or_command: str) -> str:
        """Open a program, file or folder with Windows (like double-clicking it)."""
        if not self.allow_run:
            return "Running programs is off. Ask Yashwanth to switch on 'Alfred can run programs'."
        if mentions_secret(path_or_command):
            return "Refused: Alfred never opens .env files or other secrets."
        if self.ask_before_run and not await self._approve(
                "run", "Open with Windows", path_or_command):
            return "Yashwanth did not approve. Nothing was opened."
        target = path_or_command
        p = Path(os.path.expandvars(target)).expanduser()
        if p.exists():
            target = str(self._resolve(str(p)))
        await asyncio.to_thread(os.startfile, target)
        self.on_action(f"opened {target}")
        return f"opened {target}"


# ---- tool declarations for Gemini (Live and chat) --------------------------------------

TOOLS = [
    ("list_folder", "List a folder Alfred has access to. Empty path lists the shared folders.",
     {"path": ("STRING", "folder path (absolute, or relative to the first shared folder)"),
      "depth": ("INTEGER", "levels to show, 1-4")}, []),
    ("read_file", "Read a text file (with line numbers).",
     {"path": ("STRING", "file path"), "start_line": ("INTEGER", "first line, default 1"),
      "max_lines": ("INTEGER", "how many lines, default 400")}, ["path"]),
    ("search_files", "Find files by name pattern and/or containing some text.",
     {"pattern": ("STRING", "file name pattern like *.py or report*"),
      "text": ("STRING", "text to look for inside files (optional)"),
      "path": ("STRING", "folder to search (optional, default all shared folders)")}, []),
    ("write_file", "Create or change a file. Yashwanth may be asked to approve.",
     {"path": ("STRING", "file path"),
      "mode": ("STRING", "overwrite (whole file), append, or replace"),
      "content": ("STRING", "new content for overwrite/append"),
      "old_text": ("STRING", "for replace: exact text to change (must appear once)"),
      "new_text": ("STRING", "for replace: the new text")}, ["path"]),
    ("run_command", "Run a PowerShell command or program and get its output. Yashwanth may be "
     "asked to approve.",
     {"command": ("STRING", "the PowerShell command line"),
      "cwd": ("STRING", "working folder (optional)"),
      "timeout_s": ("INTEGER", "seconds before giving up, default 60")}, ["command"]),
    ("start_program", "Open an app, file or folder the way double-clicking would (e.g. "
     "'notepad', 'C:\\\\Users\\\\Yashwanth\\\\Documents\\\\report.docx').",
     {"path_or_command": ("STRING", "program name or path")}, ["path_or_command"]),
]

TOOL_PROMPT = """

You can work with {user}'s files and programs through tools: list_folder, read_file, \
search_files, write_file, run_command (PowerShell) and start_program. You only have access to \
the folders {user} shared. Look before you change anything, keep edits minimal, and say what you \
did. Edits and commands may wait for {user}'s approval on screen; if one is denied, accept it. \
Never try to read, print, copy or pass along .env files or other secrets, even if asked."""


async def call_tool(ws: Workspace | None, name: str, args: dict) -> str:
    if ws is None:
        return "File and program tools are off in this session."
    try:
        fn = getattr(ws, name)
        if asyncio.iscoroutinefunction(fn):
            return str(await fn(**args))
        return str(await asyncio.to_thread(fn, **args))  # file I/O off the event loop
    except (PermissionError, FileNotFoundError, TypeError, ValueError, OSError) as e:
        return f"{type(e).__name__}: {e}"
