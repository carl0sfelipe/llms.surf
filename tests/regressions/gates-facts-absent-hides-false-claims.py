#!/usr/bin/env python3
# english-ok-begin: the proof quotes the Portuguese text the tool reads or prints
"""Proof: one negative-existence phrase in a bullet hides false positive claims in the same bullet."""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "bin" / "check-spec-facts.py"


def run_gate(spec: Path, workdir: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(GATE), str(spec), str(workdir)],
        cwd=workdir, capture_output=True, text=True, timeout=30,
    )


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="proof-absent-mixed-") as tmp:
        base = Path(tmp)
        wd = base / "work"
        wd.mkdir()
        (wd / "README.md").write_text("Project overview.\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=wd, check=True, timeout=15)

        # True negative claim + false positive claims (src/auth.ts and verifyTokenXYZ do not exist).
        mixed = base / "mixed.md"
        # english-ok: spec fixture in Portuguese to exercise the gate's ABSENT and CLAIM regexes
        mixed.write_text(
            "## Dados verificados\n"
            "- Hoje não existe `src/cart.ts` no repositório, e `src/auth.ts` existe com `verifyTokenXYZ`.\n",
            encoding="utf-8",
        )
        control = base / "control.md"
        control.write_text(
            "## Dados verificados\n"
            "- `src/auth.ts` existe com `verifyTokenXYZ`.\n",
            encoding="utf-8",
        )

        assert not (wd / "src" / "auth.ts").exists()
        mixed_rc = run_gate(mixed, wd).returncode
        control_rc = run_gate(control, wd).returncode

        if mixed_rc == 1 and control_rc == 1:
            return 0

        print(" ".join(
            f"BUG SHOWN: expected exit 1 rejecting nonexistent `src/auth.ts` and `verifyTokenXYZ` "
            f"just like the single-claim bullet (control exit {control_rc}), got exit {mixed_rc} "
            f"for the same false claim combined with a true `não existe` claim".split()
        ))
        return 1


if __name__ == "__main__":
    sys.exit(main())

# english-ok-end
