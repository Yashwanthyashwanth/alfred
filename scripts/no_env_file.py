"""Pre-commit hook: refuse to commit any file named .env."""
import sys
from pathlib import PurePath

bad = [f for f in sys.argv[1:] if PurePath(f.replace("\\", "/")).name == ".env"]
for f in bad:
    print(f"refusing to commit secrets file: {f}")
sys.exit(1 if bad else 0)
