#!/usr/bin/env python3
"""Proof: bin/oracfit-acao.py cuts a --step at the first pipe and drops the rest silently.

`acao add ... --step "Run ps aux | grep node"` exits 0, but the GUI shows the micro-step as
"Run ps aux": everything after the pipe is thrown away (it is neither href= nor copy=), so the
owner follows a truncated instruction. Expected: the step is recorded whole or the add is refused
(exit 2, nothing written). Exits 1 printing one 'BUG SHOWN: expected ..., got ...' line when the
bug reproduces, 0 when fixed.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "bin" / "oracfit-acao.py"
STEP = "Run ps aux | grep node"


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="acao-step-") as tmp_s:
        actions = Path(tmp_s) / "actions.jsonl"
        run = subprocess.run(
            [sys.executable, "-B", str(CLI), "--file", str(actions), "add", "check-process",
             "--title", "Check the process", "--plain", "See if the server is still up.",
             "--step", STEP],
            capture_output=True, text=True, timeout=30)

        recorded = [json.loads(line) for line in actions.read_text(encoding="utf-8").splitlines()
                    if line.strip()] if actions.exists() else []
        if run.returncode == 2 and not recorded:
            print("OK: a step with a stray part is refused and nothing is written")
            return 0
        texts = [s.get("text") for ev in recorded for s in ev.get("steps") or []]
        if run.returncode == 0 and texts == [STEP]:
            print(f"OK: the step text is recorded whole ({texts[0]!r})")
            return 0
        got = f"exit {run.returncode} with step text {texts[0]!r}" if texts else f"exit {run.returncode}"
        print(
            f"BUG SHOWN: expected the step {STEP!r} to be recorded whole or the add to be refused, "
            f"got {got}"
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
