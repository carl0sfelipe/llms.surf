#!/usr/bin/env python3
"""Proof: delegation-check.py divides by zero when DELIVERABLES line budgets sum to zero."""
import sys

sys.dont_write_bytecode = True

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TARGET = ROOT / "bin" / "delegation-check.py"


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="proof-dc-zero-")).resolve()
    try:
        spec = tmp / "spec.md"
        spec.write_text("# Cleanup\n\n## DELIVERABLES\n- src/cleanup.py (<= 0 lines)\n", encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-B", str(TARGET), str(spec),
             "--executor", "claude-sonnet-5", "--workdir", str(tmp),
             "--prices", str(ROOT / "core" / "prices.json"), "--json"],
            capture_output=True, text=True, timeout=30, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        ok = False
        detail = ""
        if proc.returncode in (0, 10, 3, 4) and "Traceback" not in proc.stderr:
            if proc.returncode in (0, 10):
                try:
                    json.loads(proc.stdout)
                    ok = True
                except Exception as exc:
                    detail = f"unparseable json: {exc}"
            else:
                ok = True
        else:
            last_err = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else "<empty stderr>"
            detail = f"exit={proc.returncode}, stderr last line: {last_err}"

        if ok:
            print("OK: zero line budget handled with a documented exit code, no crash")
            return 0
        print(
            "BUG SHOWN: expected delegation-check to return a documented exit code (0/10/3/4) for a 0-line budget, "
            f"got {detail}"
        )
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
