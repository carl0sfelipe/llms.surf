#!/usr/bin/env python3
"""Proof: check-spec-facts.py finds literals inside the spec file itself when spec is in workdir."""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "bin" / "check-spec-facts.py"


def one_line(text: str) -> str:
    return " ".join(str(text).split())


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp) / "work"
        specs = wd / "specs"
        specs.mkdir(parents=True)
        (wd / "README.md").write_text("hello world\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=wd, check=True, timeout=15)

        ghost = "ghost-module-abc123.ts"
        spec = specs / "task.md"
        spec.write_text(
            "## Verified data\n"
            f"- The repository already contains `{ghost}` in its source tree.\n",
            encoding="utf-8",
        )
        assert not (wd / ghost).exists()

        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), str(spec), str(wd)],
            capture_output=True, text=True, timeout=30,
        )
        if proc.returncode == 1:
            return 0
        got = f"exit {proc.returncode}: {one_line(proc.stdout or proc.stderr)}"
        print(f"BUG SHOWN: expected exit 1 because {ghost} does not exist in the workdir, "
              f"got {got} (git grep matched the spec file itself)")
        return 1


if __name__ == "__main__":
    sys.exit(main())
