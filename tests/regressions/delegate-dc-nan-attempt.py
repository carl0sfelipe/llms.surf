#!/usr/bin/env python3
"""Proof: delegation-check.py crashes on NaN/Infinity attempt values read from the ledger."""
import sys

sys.dont_write_bytecode = True

import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

TARGET = Path(__file__).resolve().parents[2] / "bin" / "delegation-check.py"


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="proof-dc-nan-")).resolve()
    try:
        workdir = tmp / "w"
        ledger_dir = workdir / ".dispatch" / "ledger"
        ledger_dir.mkdir(parents=True)
        rows = [json.dumps({"model_id": "claude-sonnet-5", "attempt": "NaN", "status": "pass"}) for _ in range(3)]
        (ledger_dir / "mode.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")

        spec = tmp / "spec.md"
        spec.write_text("# Task\n\n## DELIVERABLES\n- src/a.py (<= 100 lines)\n", encoding="utf-8")

        proc = subprocess.run(
            [sys.executable, "-B", str(TARGET), str(spec),
             "--executor", "claude-sonnet-5", "--workdir", str(workdir),
             "--prices", str(Path(__file__).resolve().parents[2] / "core" / "prices.json"), "--json"],
            capture_output=True, text=True, timeout=30, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        ok = False
        detail = ""
        if proc.returncode in (0, 10):
            try:
                data = json.loads(proc.stdout)
                att = data["attempts"]
                if isinstance(att, (int, float)) and math.isfinite(att) and "Traceback" not in proc.stderr:
                    ok = True
                else:
                    detail = f"non-finite attempts in output: {data}"
            except Exception as exc:
                detail = f"unparseable json: {exc}"
        else:
            last_err = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else "<empty stderr>"
            detail = f"exit={proc.returncode}, stderr last line: {last_err}"

        if ok:
            print("OK: non-finite ledger attempts ignored and verdict computed cleanly")
            return 0
        print(
            "BUG SHOWN: expected non-finite ledger attempt values to be skipped like malformed 'x' (exit 0 or 10), "
            f"got {detail}"
        )
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
