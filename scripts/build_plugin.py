"""Copy the engine the try-trading-rule skill runs into plugins/mini-hedge-fund, from the real source.

The skill folder must stand alone once installed, so it carries fund.py and the hedgefund package's
Python files, nothing else (the dashboard's page is left out: the skill only runs one-shot commands).
``--check`` builds into a temporary folder and fails when the committed copy differs, so CI catches
a plugin left behind by a change to the engine. Standard library only, like the rest of the repo.

    python scripts/build_plugin.py          # rebuild the copy
    python scripts/build_plugin.py --check  # fail if it is out of date
"""

from __future__ import annotations

import filecmp
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "mini-hedge-fund"
TARGET = PLUGIN / "skills" / "try-trading-rule" / "scripts"
MAX_BYTES = 256 * 1024  # the most a plugin script may be


def sources() -> list[Path]:
    files = [ROOT / "fund.py"] + sorted((ROOT / "hedgefund").glob("*.py"))
    for path in files:
        if path.stat().st_size > MAX_BYTES:
            raise SystemExit(f"{path.relative_to(ROOT)} is over 256 KB, the most a plugin script may be.")
    return files


def build(out: Path) -> None:
    if out.exists():
        shutil.rmtree(out)
    for path in sources():
        dest = out / path.relative_to(ROOT)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)


def listing(folder: Path) -> list[str]:
    return sorted(str(p.relative_to(folder)).replace("\\", "/") for p in folder.rglob("*")
                  if p.is_file() and "__pycache__" not in p.parts)


def check_versions() -> None:
    text = (ROOT / "hedgefund" / "__init__.py").read_text(encoding="utf-8")
    version = re.search(r'__version__ = "([^"]+)"', text).group(1)
    for manifest in (".claude-plugin/plugin.json", ".codex-plugin/plugin.json"):
        found = json.loads((PLUGIN / manifest).read_text(encoding="utf-8"))["version"]
        if found != version:
            raise SystemExit(f"{manifest} says {found}, hedgefund/__init__.py says {version}.")


def main(argv: list[str]) -> int:
    check_versions()
    if "--check" not in argv:
        build(TARGET)
        print(f"Built {TARGET.relative_to(ROOT)} ({len(listing(TARGET))} files).")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        fresh = Path(tmp) / "scripts"
        build(fresh)
        want, have = listing(fresh), listing(TARGET) if TARGET.exists() else []
        differ = sorted({name for name in set(want) | set(have)
                         if name not in want or name not in have
                         or not filecmp.cmp(fresh / name, TARGET / name, shallow=False)})
    if differ:
        shown = ", ".join(differ[:5]) + (", ..." if len(differ) > 5 else "")
        print(f"The plugin's copy of the engine is out of date ({shown}). Run: python scripts/build_plugin.py",
              file=sys.stderr)
        return 1
    print(f"Plugin copy is current ({len(want)} files).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
