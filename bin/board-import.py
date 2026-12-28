#!/usr/bin/env python3
"""board-import.py — bring a board into the panel, or export one.

    board-import.py --logs-dir DIR --board NAME FILE.json      import (adds, updates, never deletes)
    board-import.py --logs-dir DIR --board NAME --export       print the board as an import file

File: {"meta": {"title", "columns", "stages", "agents", …}, "cards": [{"id", "title", "status", …, "updated_at"}]}.
Fields: bin/lib_board.py. Importing twice changes nothing; a card edited in the panel after the
file's `updated_at` keeps the panel's version. Boards stay on this machine: do not commit the file.

Exit: 0 = done, 3 = usage or invalid file (nothing is written).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lib_board  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--logs-dir", required=True, type=Path)
    ap.add_argument("--board", required=True)
    ap.add_argument("--export", action="store_true")
    ap.add_argument("file", nargs="?", type=Path)
    a = ap.parse_args()
    try:
        if a.export:
            data = lib_board.load(a.logs_dir, a.board)
            if data is None:
                raise lib_board.BoardError(f"no board {a.board!r}")
            keep = (*lib_board.TEXT_FIELDS, "id", "order", "depends", "base", "updated_at")
            print(json.dumps({"meta": data["meta"], "cards": [{k: c[k] for k in keep if k in c} for c in data["cards"].values()]},
                             ensure_ascii=False, indent=1))
            return 0
        if a.file is None:
            raise lib_board.BoardError("which file?")
        if not a.logs_dir.is_dir():
            raise lib_board.BoardError(f"no such logs folder: {a.logs_dir}")
        print(json.dumps(lib_board.import_board(a.logs_dir, a.board, json.loads(a.file.read_text(encoding="utf-8")))))
        return 0
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
