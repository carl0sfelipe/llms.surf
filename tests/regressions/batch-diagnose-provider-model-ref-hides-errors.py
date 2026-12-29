#!/usr/bin/env python3
"""Proof: bin/diagnose-hang.sh — section 4 filters the stored errors with `alvo not in mid`,
where mid is the message's modelID. opencode stores the provider and the model apart
(providerID / modelID), so a model ref written as <provider>/<model> — the exact form
dispatch-escalate.sh prints for its tiers and the form the same script's section 5 accepts —
never matches: every error of that model is skipped and the tool prints the all-clear of
section 4 ("no stored error"), which sends fluxos/diagnose down its lost-answer branch instead
of the error-in-database branch.

Scenario: a temp opencode.db whose `message` table holds one assistant message with an
error for providerID=opencode, modelID=<the tier-2 model of dispatch-escalate.sh>.
The script is called with that model ref exactly as dispatch-escalate.sh names it.

Runs the real diagnose-hang.sh with DB_PATH pointing to the temp database; no network.
Exit 1 with one BUG SHOWN line when the stored error is hidden behind the all-clear.
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "bin" / "diagnose-hang.sh"


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="diagnose-model-ref-"))
    try:
        # Take the model ref from the dispatcher itself (second tier of mode 2), not from here.
        escalate = (REPO / "bin" / "dispatch-escalate.sh").read_text(errors="replace")
        m = re.search(r'^\s*2\)\s*TIERS=\("[^"]*" "([^"]+)"\)', escalate, re.M)
        if not m:
            print(f"PROOF ERROR: could not read the tier list from dispatch-escalate.sh")
            return 2
        ref = m.group(1)
        provider, model_id = ref.split("/", 1)

        db = tmp / "opencode.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE message(id TEXT PRIMARY KEY, session_id TEXT, data TEXT, "
                    "time_created INTEGER)")
        data = {"role": "assistant", "providerID": provider, "modelID": model_id, "mode": "build",
                "error": {"name": "ProviderError",
                          "data": {"message": "429 Too Many Requests - rate limit exceeded"}}}
        con.execute("INSERT INTO message VALUES (?,?,?,?)",
                    ("m1", "ses_1", json.dumps(data), int(time.time() * 1000)))
        con.commit()
        con.close()

        env = {k: v for k, v in os.environ.items() if k not in ("DB_PATH", "MODEL_REGISTRY")}
        env.update({"DB_PATH": str(db), "HOME": str(tmp)})

        def run(arg):
            p = subprocess.run(["bash", str(SCRIPT), arg, "30"], env=env,
                               capture_output=True, text=True, timeout=25, errors="replace")
            sec = p.stdout.split("── 4.", 1)[1].split("── 5.", 1)[0] if "── 4." in p.stdout else ""
            return p.returncode, [l.strip() for l in sec.splitlines() if l.strip()], p.stdout

        _, section, _ = run(ref)
        listed = [l for l in section if l.startswith("❌") and model_id in l]
        if listed:
            return 0
        # english-ok-begin: the all-clear line is the script's own pt-BR wording
        allclear = [l for l in section if "nenhum erro gravado" in l]
        # english-ok-end
        _, control, _ = run(model_id)
        control_ok = any(l.startswith("❌") and model_id in l for l in control)
        print(f"BUG SHOWN: expected section 4 to list the error stored for {ref}, got "
              f"'{allclear[0] if allclear else section}' (the same database with the bare id "
              f"{model_id} instead: {'error listed' if control_ok else 'error not listed either'})")
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
