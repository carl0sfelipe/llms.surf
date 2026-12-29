#!/usr/bin/env python3
# english-ok-begin: the proof quotes the Portuguese text the tool reads or prints
"""Proof: imperative instruction containing `contém` is treated as a present-existence claim and refused."""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "bin" / "check-spec-facts.py"


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="proof-imperative-facts-") as tmp:
        base = Path(tmp)
        wd = base / "work"
        wd.mkdir()
        (wd / "README.md").write_text("Existing project readme.\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=wd, check=True, timeout=15)

        # english-ok: Portuguese imperative instruction to exercise the gate's CLAIM regex
        spec = base / "spec.md"
        spec.write_text(
            "## Dados verificados\n"
            "- O arquivo `README.md` existe no repositório.\n\n"
            "## O que fazer\n"
            "Crie `dist/resumo.json` com um objeto que contém `status` e `message`.\n",
            encoding="utf-8",
        )
        assert not (wd / "dist" / "resumo.json").exists()

        proc = subprocess.run(
            [sys.executable, "-B", str(GATE), str(spec), str(wd)],
            cwd=wd, capture_output=True, text=True, timeout=30,
        )
        if proc.returncode == 0:
            return 0

        first = proc.stderr.strip().splitlines()
        detail = first[0].strip() if first else proc.stdout.strip()[:120]
        print(" ".join(
            f"BUG SHOWN: expected exit 0 for imperative task to create `dist/resumo.json` with "
            f"fields `status` and `message` (docstring states imperative literals are free), got "
            f"exit {proc.returncode}: {detail}".split()
        ))
        return 1


if __name__ == "__main__":
    sys.exit(main())

# english-ok-end
