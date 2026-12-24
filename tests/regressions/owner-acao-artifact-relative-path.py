#!/usr/bin/env python3
"""Proof: bin/oracfit-acao.py records a relative --artifact / --context as given.

An agent working inside its project folder runs `acao add ... --artifact out/report.md
--context notes.md` and gets exit 0. The panel server that checks the artifact later runs from its
own folder, so the owner's GUI shows the red "sumiu" (file gone) seal for a file that exists.
Expected: the artifact recorded by add is found whatever folder the panel runs from.
Exits 1 printing one 'BUG SHOWN: expected ..., got ...' line when the bug reproduces, 0 when fixed.
"""
import importlib.util
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "bin" / "oracfit-acao.py"


def load_cli():
    spec = importlib.util.spec_from_file_location("oracfit_acao_proof", CLI)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="acao-artifact-") as tmp_s:
        tmp = Path(tmp_s)
        agent_dir = tmp / "agent" / "project"
        (agent_dir / "out").mkdir(parents=True)
        notes = agent_dir / "notes.md"
        notes.write_text("notes\n", encoding="utf-8")
        report = agent_dir / "out" / "report.md"
        report.write_text("report\n", encoding="utf-8")
        # the context is older than the artifact: the artifact is the current one
        os.utime(notes, (1_700_000_000, 1_700_000_000))
        os.utime(report, (1_700_000_100, 1_700_000_100))
        panel_dir = tmp / "panel-home"
        panel_dir.mkdir()
        actions = tmp / "actions.jsonl"

        run = subprocess.run(
            [sys.executable, "-B", str(CLI), "--file", str(actions), "add", "read-report",
             "--title", "Read the report", "--plain", "Open the generated report.",
             "--command", "cat out/report.md",
             "--artifact", "out/report.md", "--context", "notes.md"],
            cwd=agent_dir, capture_output=True, text=True, timeout=30)
        if run.returncode != 0:
            print(f"setup failed: add refused the action: {run.stderr or run.stdout}", file=sys.stderr)
            return 2

        mod = load_cli()
        os.chdir(panel_dir)
        try:
            items = mod.open_list(actions)
            info = mod.gui_item(items[0])["artifact"] if items else {}
        finally:
            os.chdir(ROOT)

        if info.get("status") == "ok":
            print(f"OK: the artifact recorded by add is found from another folder ({info.get('path')})")
            return 0
        print(
            "BUG SHOWN: expected the artifact of a recorded action to be found by a panel started in "
            f"another folder (status ok), got status '{info.get('status')}' for recorded path "
            f"'{info.get('path')}'"
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
