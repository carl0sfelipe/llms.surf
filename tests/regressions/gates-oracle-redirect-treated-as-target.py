#!/usr/bin/env python3
# english-ok-begin: the proof quotes the Portuguese text the tool reads or prints
"""Proof: `2>/dev/null` makes check-oracle.py treat /dev/null as a grep target and reject a valid oracle."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "bin" / "check-oracle.py"

ORACLE = "grep -qE '(const|let) cartTotal' src/app.ts 2>/dev/null"


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="proof-redirect-grep-") as tmp:
        base = Path(tmp)
        before = base / "before"
        after = base / "after"
        (before / "src").mkdir(parents=True)
        (after / "src").mkdir(parents=True)

        (before / "src" / "app.ts").write_text("export const base = 1;\nlet count = 0;\n", encoding="utf-8")
        (after / "src" / "app.ts").write_text(
            "export const base = 1;\nlet count = 0;\nexport const cartTotal = 3;\n", encoding="utf-8",
        )

        # Show the oracle itself fails pre-work and passes post-work (i.e. it measures work).
        raw_before = subprocess.run(["bash", "-c", ORACLE], cwd=before, capture_output=True, timeout=15)
        raw_after = subprocess.run(["bash", "-c", ORACLE], cwd=after, capture_output=True, timeout=15)
        shutil.rmtree(after)

        spec = base / "spec.md"
        spec.write_text(f"## Oráculo\n- comando: {ORACLE}\n", encoding="utf-8")
        gate = subprocess.run(
            [sys.executable, "-B", str(GATE), str(spec), str(before)],
            cwd=before, capture_output=True, text=True, timeout=30,
        )

        if (raw_before.returncode == 1 and raw_after.returncode == 0 and gate.returncode == 0):
            return 0

        msg = gate.stderr.strip().splitlines()
        detail = msg[1].strip() if len(msg) > 1 else (gate.stdout.strip()[:120] or f"exit {gate.returncode}")
        print(" ".join(
            f"BUG SHOWN: expected exit 0 for valid oracle `{ORACLE}` (fails pre-work with "
            f"{raw_before.returncode}, passes post-work with {raw_after.returncode}), got exit "
            f"{gate.returncode}: {detail}".split()
        ))
        return 1


if __name__ == "__main__":
    sys.exit(main())

# english-ok-end
