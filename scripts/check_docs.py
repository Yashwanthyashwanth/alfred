"""CI check: code changes must come with doc changes (or say why not).

Fails when a push/PR changes files under src/ but none of README.md, CHANGELOG.md, CLAUDE.md or
docs/, unless a commit message in the range contains "Docs: none needed".

Usage: python scripts/check_docs.py <base-ref> [<head-ref>]
"""

from __future__ import annotations

import subprocess
import sys


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else "HEAD~1"
    head = sys.argv[2] if len(sys.argv) > 2 else "HEAD"
    files = [f for f in git("diff", "--name-only", f"{base}..{head}").splitlines() if f]
    code = [f for f in files if f.startswith("src/")]
    docs = [f for f in files if f.startswith("docs/") or f in ("README.md", "CHANGELOG.md", "CLAUDE.md")]
    if not code or docs:
        print(f"docs check ok: {len(code)} code file(s), {len(docs)} doc file(s) changed")
        return 0
    messages = git("log", "--format=%B", f"{base}..{head}")
    if "docs: none needed" in messages.lower():
        print("docs check ok: commit says 'Docs: none needed'")
        return 0
    print("Code changed without any doc change:\n  " + "\n  ".join(code))
    print("Update the docs it affects (see docs/README.md), or add 'Docs: none needed, because ...' "
          "to the commit message.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
