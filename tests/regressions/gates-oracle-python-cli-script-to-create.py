#!/usr/bin/env python3
# english-ok-begin: the proof quotes the Portuguese text the tool reads or prints
"""Proof: python3 <missing script inside workdir> is rejected exit 2 although the missing file IS the work."""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "bin" / "check-oracle.py"

RUN_ORACLE = "python3 scripts/new_tool.py"
OPEN_ORACLE = "python3 -c \"open('scripts/new_tool.py').read()\""


def run_gate(spec: Path, workdir: Path) -> int:
    return subprocess.run(
        [sys.executable, "-B", str(GATE), str(spec), str(workdir)],
        cwd=workdir, capture_output=True, text=True, timeout=30,
    ).returncode


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="proof-pyscript-create-") as tmp:
        base = Path(tmp)
        wd = base / "work"
        (wd / "scripts").mkdir(parents=True)

        spec_run = base / "run.md"
        spec_run.write_text(f"## Oráculo\n- comando: {RUN_ORACLE}\n", encoding="utf-8")
        spec_open = base / "open.md"
        spec_open.write_text(f"## Oráculo\n- comando: {OPEN_ORACLE}\n", encoding="utf-8")

        assert not (wd / "scripts" / "new_tool.py").exists()
        run_gate_rc = run_gate(spec_run, wd)
        open_gate_rc = run_gate(spec_open, wd)

        # Simulate the completed work: both oracles pass once the deliverable script exists.
        (wd / "scripts" / "new_tool.py").write_text('print("tool ready")\n', encoding="utf-8")
        raw_run_after = subprocess.run(["bash", "-c", RUN_ORACLE], cwd=wd, capture_output=True, timeout=15).returncode
        raw_open_after = subprocess.run(["bash", "-c", OPEN_ORACLE], cwd=wd, capture_output=True, timeout=15).returncode

        if (run_gate_rc == 0 and open_gate_rc == 0 and raw_run_after == 0 and raw_open_after == 0):
            return 0

        print(" ".join(
            f"BUG SHOWN: expected exit 0 from check-oracle for `python3 scripts/new_tool.py` before "
            f"the deliverable script is created (same pre-work file missing state that "
            f"`python3 -c \"open(...)\"` gets exit {open_gate_rc}, and both pass post-work), got "
            f"exit {run_gate_rc} (post-work oracle exits {raw_run_after})".split()
        ))
        return 1


if __name__ == "__main__":
    sys.exit(main())

# english-ok-end
