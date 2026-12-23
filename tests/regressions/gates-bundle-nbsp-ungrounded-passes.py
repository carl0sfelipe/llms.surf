#!/usr/bin/env python3
# english-ok-begin: the proof quotes the Portuguese text the tool reads or prints
"""Proof: non-breaking spaces between number and unit hide ungrounded facts from check-bundle-facts.py."""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "bin" / "check-bundle-facts.py"


def run_gate(spec: Path, bundle: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(GATE), str(spec), str(bundle)],
        capture_output=True, text=True, timeout=30,
    )


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="proof-nbsp-facts-") as tmp:
        base = Path(tmp)
        spec = base / "spec.md"
        spec.write_text(
            "## Dados verificados\n"
            "- Price: R$ 4.290,00; RAM: 24GB; power: 120 W.\n",
            encoding="utf-8",
        )

        # Same three invented values, only typography differs (regular space vs U+00A0 NBSP).
        plain = base / "plain.md"
        plain.write_text(
            "Offer at R$ 9.999,00 with 64 GB RAM and 450 W power draw.\n",
            encoding="utf-8",
        )
        nbsp = base / "nbsp.md"
        nbsp.write_text(
            "Oferta por R$\u00a09.999,00 com 64\u00a0GB de memória e consumo de 450\u00a0W.\n",
            encoding="utf-8",
        )

        plain_rc = run_gate(spec, plain).returncode
        nbsp_proc = run_gate(spec, nbsp)
        nbsp_rc = nbsp_proc.returncode

        if plain_rc == 1 and nbsp_rc == 1:
            return 0

        summary = " ".join(nbsp_proc.stdout.split())[:120]
        print(" ".join(
            f"BUG SHOWN: expected exit 1 rejecting ungrounded R$ 9.999,00 / 64 GB / 450 W regardless "
            f"of NBSP spacing (ASCII-space version got exit {plain_rc}), got exit {nbsp_rc} "
            f"({summary})".split()
        ))
        return 1


if __name__ == "__main__":
    sys.exit(main())

# english-ok-end
