#!/usr/bin/env python3
"""Proof: bin/diagnose-hang.sh — section 3 asks the one objective question the tool exists for
("does the session exist in the database?") but treats every answer except the literal "0" as
"session exists". When sqlite3 cannot answer — corrupt or foreign file, locked database,
missing sqlite3 binary, a schema without the message table — the query's stderr is discarded,
the fallback prints "?" and the script still tells the operator that the session exists and
the error, if any, is in the database. That is a diagnosis out of no evidence, and
fluxos/diagnose/step-01-triagem.md routes on it: only the "no session created" verdict goes to
the before-provider branch, so an unreadable database never reaches it.

Scenario: DB_PATH points to a file that is not an SQLite database.
Runs the real diagnose-hang.sh offline (it only reads the temp file and the local process
list). Exit 1 with one BUG SHOWN line when the unreadable database still yields the
"session exists" verdict.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "bin" / "diagnose-hang.sh"


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="diagnose-unreadable-db-"))
    try:
        db = tmp / "opencode.db"
        db.write_text("this file is not a sqlite database\n")
        env = {k: v for k, v in os.environ.items() if k != "DB_PATH"}
        env.update({"DB_PATH": str(db), "HOME": str(tmp)})
        proc = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True,
                              text=True, timeout=25, errors="replace")
        lines = [l.rstrip() for l in proc.stdout.splitlines()]
        # english-ok-begin: both labels are the script's own pt-BR wording
        count = next((l.split(":", 1)[1].strip() for l in lines if "sessões com mensagem:" in l), None)
        claim = next((l.strip() for l in lines if "sessão existe" in l), None)
        # english-ok-end
        if count is None or count.isdigit() or claim is None:
            return 0
        # english-ok-begin: quotes the script's own pt-BR verdict
        print(f"BUG SHOWN: expected no 'sessão existe' verdict while the session count is "
        # english-ok-end
              f"'{count}' (database unreadable, exit {proc.returncode}), got '{claim}'")
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
