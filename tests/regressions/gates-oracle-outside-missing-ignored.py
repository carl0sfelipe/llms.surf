#!/usr/bin/env python3
# english-ok-begin: the proof quotes the Portuguese text the tool reads or prints
"""Proof: a missing path outside workdir is excused whenever another missing path is inside workdir."""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "bin" / "check-oracle.py"


def run_gate(spec: Path, workdir: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(GATE), str(spec), str(workdir)],
        cwd=workdir, capture_output=True, text=True, timeout=30,
    )


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="proof-outside-fnf-") as tmp:
        base = Path(tmp)
        wd = base / "work"
        wd.mkdir()
        (wd / "README.md").write_text("existing input\n", encoding="utf-8")
        # Shared fixture path outside workdir that never exists and cannot be produced in workdir.
        outside = base / "shared-fixtures" / "missing-input.txt"
        assert not outside.exists()

        control = base / "control.md"
        control.write_text(f"## Oráculo\n- comando: grep -n expected {outside} README.md\n", encoding="utf-8")
        mixed = base / "mixed.md"
        mixed.write_text(f"## Oráculo\n- comando: grep -n expected {outside} out/actual.txt\n", encoding="utf-8")

        control_rc = run_gate(control, wd).returncode
        mixed_rc = run_gate(mixed, wd).returncode
        assert not (wd / "out" / "actual.txt").exists()

        if control_rc == 2 and mixed_rc == 2:
            return 0

        print(" ".join(
            f"BUG SHOWN: expected exit 2 (broken oracle citing missing file outside workdir "
            f"{outside}), got exit {mixed_rc} once a second missing path inside workdir is added, "
            f"while the same missing outside path alone got exit {control_rc}".split()
        ))
        return 1


if __name__ == "__main__":
    sys.exit(main())

# english-ok-end
