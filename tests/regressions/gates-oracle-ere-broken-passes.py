#!/usr/bin/env python3
# english-ok-begin: the proof quotes the Portuguese text the tool reads or prints
"""Proof: grep ERE compile errors with exit 2 pass check-oracle.py as exit 0 (fails correctly)."""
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
    with tempfile.TemporaryDirectory(prefix="proof-ere-broken-") as tmp:
        base = Path(tmp)
        wd = base / "work"
        wd.mkdir()
        (wd / "src").mkdir()
        (wd / "src" / "app.ts").write_text("export const value = 1;\n", encoding="utf-8")

        # Invalid ERE patterns rejected by grep itself (exit 2) in EVERY possible file content.
        oracles = [
            r"grep -E '[z-a]cartTotal' src/app.ts",
            r"grep -E 'cartTotal\' src/app.ts",
        ]
        codes = []
        for idx, cmd in enumerate(oracles):
            # Prove the pattern itself is broken, not merely unmatched on current content.
            direct = subprocess.run(["grep", "-E", cmd.split("'")[1], "src/app.ts"],
                                    cwd=wd, capture_output=True, text=True, timeout=10)
            if direct.returncode != 2:
                continue  # environment's grep accepts this pattern; skip variant
            spec = base / f"spec-{idx}.md"
            spec.write_text(f"## Oráculo\n- comando: {cmd}\n", encoding="utf-8")
            codes.append((cmd, run_gate(spec, wd).returncode, direct.returncode))

        if len(codes) == len(oracles) and all(gate_rc == 2 for _, gate_rc, _ in codes):
            return 0

        details = ", ".join(f"{cmd!r} -> gate exit {gate_rc} (grep itself exited {raw_rc})"
                            for cmd, gate_rc, raw_rc in codes) or "no variant tested"
        print(" ".join(
            f"BUG SHOWN: expected check-oracle exit 2 (broken oracle) for ERE patterns grep "
            f"cannot compile, got {details}".split()
        ))
        return 1


if __name__ == "__main__":
    sys.exit(main())

# english-ok-end
