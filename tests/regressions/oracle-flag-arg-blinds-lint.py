#!/usr/bin/env python3
"""Proof: a grep flag that takes a value (-C 2) hides the escaped-pipe ERE defect from lint."""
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
        (wd / "a.ts").write_text("const a = 1;\nlet b = 2;\n", encoding="utf-8")
        spec = Path(tmp) / "spec.md"
        # Escaped pipe in ERE searches for literal "const|let", never valid TS alternation.
        spec.write_text("## Oracle\n- command: grep -E -C 2 'const\\|let' a.ts\n", encoding="utf-8")

        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), str(spec), str(wd)],
            cwd=wd, capture_output=True, text=True, timeout=30,
        )
        if proc.returncode == 2:
            return 0
        detail = " ".join((proc.stdout or proc.stderr).split())[:160]
        print("BUG SHOWN: expected exit 2 for ERE pattern 'const\\|let' with escaped pipe, "
              f"got exit {proc.returncode} when -C 2 precedes the pattern ({detail})")
        return 1


if __name__ == "__main__":
    sys.exit(main())
