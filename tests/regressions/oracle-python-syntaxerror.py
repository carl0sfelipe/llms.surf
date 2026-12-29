#!/usr/bin/env python3
"""Proof: check-oracle.py classifies an oracle with a Python SyntaxError as fails-correctly (exit 0)."""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "bin" / "check-oracle.py"


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        wd = t / "work"
        wd.mkdir()
        spec = t / "spec.md"
        spec.write_text("## Oracle\n- command: python3 -c 'def broken(:'\n", encoding="utf-8")

        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), str(spec), str(wd)],
            cwd=wd, capture_output=True, text=True, timeout=30,
        )
        if proc.returncode == 2:
            return 0
        detail = " ".join((proc.stdout or proc.stderr).split())[:160]
        print("BUG SHOWN: expected exit 2 for an oracle command with a Python SyntaxError that can "
              f"never pass, got exit {proc.returncode} ({detail})")
        return 1


if __name__ == "__main__":
    sys.exit(main())
