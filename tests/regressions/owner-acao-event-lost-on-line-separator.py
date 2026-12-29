#!/usr/bin/env python3
"""Proof: bin/oracfit-acao.py loses an event whose text holds a Unicode line separator.

Titles come from agents and from pasted text, and sometimes carry U+2028 (LINE SEPARATOR), U+2029
or U+0085. JSON Lines allows them raw and add writes them raw, but the reader splits the file with
str.splitlines(), which also breaks on those three characters. The add line is cut in two, both
halves fail to parse and are skipped: `acao add` exits 0, nothing is refused, and `acao list`
shows no action. A `done` with such a title on the same line would be lost the same way.
Expected: an action added with exit 0 is listed.
Exits 1 printing one 'BUG SHOWN: expected ..., got ...' line when the bug reproduces, 0 when fixed.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "bin" / "oracfit-acao.py"
TITLE = "Final report\u2028review"


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="acao-linesep-") as tmp_s:
        actions = Path(tmp_s) / "actions.jsonl"
        added = subprocess.run(
            [sys.executable, "-B", str(CLI), "--file", str(actions), "add", "final-report",
             "--title", TITLE, "--plain", "Read the report and answer.", "--decisao"],
            capture_output=True, text=True, timeout=30)
        if added.returncode != 0:
            print(f"setup failed: add refused the action: {added.stderr or added.stdout}", file=sys.stderr)
            return 2

        listed = subprocess.run(
            [sys.executable, "-B", str(CLI), "--file", str(actions), "list", "--json"],
            capture_output=True, text=True, timeout=30)
        ids = [item.get("id") for item in json.loads(listed.stdout or "[]")]
        if ids == ["final-report"]:
            print("OK: an action whose title holds U+2028 is added and listed")
            return 0
        print(f"BUG SHOWN: expected the action added with exit 0 to be listed, got list = {ids}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
