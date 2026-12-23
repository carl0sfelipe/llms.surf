#!/usr/bin/env python3
"""Proof: skeleton_probe flags a valid pre-work oracle as broken when keywords are added by the work."""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "bin" / "check-oracle.py"


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp) / "work"
        wd.mkdir()
        target = wd / "handlers.py"
        target.write_text("HANDLERS = {}\n", encoding="utf-8")

        spec = Path(tmp) / "spec.md"
        spec.write_text("## Oracle\n- command: grep -qE '(def|class) handler' handlers.py\n", encoding="utf-8")

        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), str(spec), str(wd)],
            cwd=wd, capture_output=True, text=True, timeout=30,
        )

        # The very same oracle passes as soon as the requested work exists.
        target.write_text("HANDLERS = {}\n\ndef handler():\n    return 1\n", encoding="utf-8")
        after = subprocess.run(
            ["grep", "-qE", "(def|class) handler", "handlers.py"],
            cwd=wd, capture_output=True, timeout=10,
        )

        if proc.returncode == 0 and after.returncode == 0:
            return 0

        detail = " ".join(proc.stderr.split())[:160]
        print("BUG SHOWN: expected exit 0 (valid oracle failing because work is missing), "
              f"got exit {proc.returncode} for grep -qE '(def|class) handler' handlers.py "
              f"(oracle grep exit after adding handler: {after.returncode}) — {detail}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
