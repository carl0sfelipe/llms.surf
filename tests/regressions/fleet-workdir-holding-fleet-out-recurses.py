#!/usr/bin/env python3
"""Proof for finding workdir-holding-fleet-out-recurses.

bin/dispatch-fleet.py clone() copies the whole workdir into fleet-out/<name>/work and only skips
.git, .dispatch and __pycache__. When the workdir contains the fleet-out folder (fleet.json lives
in the repo and the item says "workdir": "."), the copy meets its own destination, copies it into
itself until Python gives up, and dispatch-fleet.py dies with RecursionError and exit 1 (the code
that means "some item failed"), leaving a tree hundreds of levels deep behind.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FLEET = ROOT / "bin" / "dispatch-fleet.py"

SPEC = """# Greeting

Create the file `greeting.txt` in the work folder with one line that contains the word PINEAPPLE.
Do not invent anything beyond this spec.
Never use declare const as a workaround.

## Verified data
- The work folder holds `README.md` with one line.

VERIFICATION: grep -q PINEAPPLE greeting.txt

## Oracle
- command: bash oracle.sh
- expected exit: 0
"""

ORACLE = """#!/bin/bash
[ -f greeting.txt ] || { echo "oracle: greeting.txt is missing"; exit 1; }
grep -q PINEAPPLE greeting.txt || { echo "oracle: greeting.txt must contain the word PINEAPPLE"; exit 1; }
exit 0
"""

FLEET_JSON = """{"lanes": {"good": {"model": "fake/good"}},
 "items": [{"name": "plain", "spec": "specs/good.md", "workdir": ".", "lane": "good", "attempts": 1}]}
"""


def depth(path: Path) -> int:
    """Deepest directory level under path (0 when path does not exist)."""
    if not path.is_dir():
        return 0
    deepest = 0
    for current, _, _ in os.walk(path):
        deepest = max(deepest, len(Path(current).relative_to(path).parts))
    return deepest


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="proof-workdir-dot-"))
    try:
        (tmp / "proj" / "specs").mkdir(parents=True)
        (tmp / "proj" / "README.md").write_text("one line\n")
        (tmp / "proj" / "oracle.sh").write_text(ORACLE)
        (tmp / "proj" / "specs" / "good.md").write_text(SPEC)
        fleet = tmp / "proj" / "fleet.json"
        fleet.write_text(FLEET_JSON)
        done = subprocess.run([sys.executable, "-B", str(FLEET), str(fleet), "--gate-only"],
                              capture_output=True, text=True, timeout=120)
        last = (done.stdout + done.stderr).strip().splitlines()[-1:] or ["<no output>"]
        work = tmp / "proj" / "fleet-out" / "plain" / "work"
        levels = depth(work)
        print(f"dispatch-fleet.py --gate-only exited with {done.returncode}; last line: {last[0]}")
        print(f"directories nested under fleet-out/plain/work: {levels}")
        if done.returncode == 1 and "RecursionError" in done.stderr:
            print("BUG SHOWN: expected the gate to report `ready plain` (exit 0) for a workdir that holds "
                  f"fleet.json, got RecursionError with exit 1 and a tree {levels} levels deep left under "
                  "fleet-out/plain/work")
            return 1
        print("OK: a workdir that contains fleet-out is handled")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
