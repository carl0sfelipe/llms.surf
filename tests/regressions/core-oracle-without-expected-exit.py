#!/usr/bin/env python3
"""Finding: bin/ledger-finalize.sh dies when the oracle has a command and no "expected exit".

The template fluxos/_comum/artefato-template.md says "exit esperado: <inteiro, default 0 se
omitido>", and bin/check-spec.sh does not ask for the line. But ledger-finalize.sh runs under
`set -euo pipefail`, so the grep that looks for the optional line exits 1 when there is nothing
to find and takes the whole finalizer with it: no ledger row, no run_finished event, no usage
row, and the lock/meta/exit files stay in PID_DIR.

The real chain runs offline: bin/dispatch.sh (real preflight gates) -> bin/run-with-fallback.sh
-> adapters/opencode/runner.sh -> a fake opencode in PATH. Exits 1 with BUG SHOWN while the
defect exists, 0 once the finalizer survives a missing "expected exit" line.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
DISPATCH = ROOT / "bin" / "dispatch.sh"
TASK = "noexit"


def finalizer_alive(task):
    done = subprocess.run(["pgrep", "-f", r"ledger-finalize\.sh %s$" % task],
                          capture_output=True, text=True)
    return done.returncode == 0


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="hunt-noexit-"))
    try:
        bin_dir, work, home = tmp / "bin", tmp / "work", tmp / "home"
        for path in (bin_dir, work, home):
            path.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=work, check=True)
        (work / "README.md").write_text("one line\n")
        (work / "oracle.sh").write_text(
            "#!/bin/bash\n[ -f out.txt ] || { echo \"oracle: out.txt is missing\"; exit 1; }\n"
            "grep -q PINEAPPLE out.txt || { echo \"oracle: out.txt must contain PINEAPPLE\"; exit 1; }\n"
            "exit 0\n")
        # Same spec tests/test-dispatch-fleet.sh uses, minus the optional "expected exit" line.
        (tmp / "spec.md").write_text("""# Greeting

Create the file `out.txt` in the work folder with one line that contains the word PINEAPPLE.
Do not invent anything beyond this spec.
Never use declare const as a workaround.

## Verified data
- The work folder holds `README.md` with one line.

VERIFICATION: grep -q PINEAPPLE out.txt

## Oracle
- command: bash oracle.sh
""")
        fake = bin_dir / "opencode"
        fake.write_text('#!/bin/bash\necho hello PINEAPPLE > out.txt\necho \'{"type":"step_finish"}\'\nexit 0\n')
        fake.chmod(0o755)
        (tmp / "registry.json").write_text(json.dumps({"models": [
            {"id": "fake/model", "provider": "fake", "cli_hints": {"opencode": "fake/model"}, "fallback": []}]}))
        env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(home), "LANG": "C.UTF-8",
            "TMPDIR": str(tmp / "tmp"), "OPENCODE_BIN": str(fake),
            "DISPATCH_RUNNER": str(ROOT / "adapters/opencode/runner.sh"),
            "DISPATCH_RUNNER_NAME": "opencode",
            "CAPABILITIES_FILE": str(ROOT / "adapters/opencode/capabilities.env"),
            "MODEL_REGISTRY": str(tmp / "registry.json"),
            "LOG_DIR": str(tmp / "logs"), "PID_DIR": str(tmp / "pids"), "LEDGER_DIR": str(tmp / "ledger"),
            "ORACFIT_WORKDIR": str(work),
            "ORACFIT_USAGE_DIR": str(tmp / "usage"), "ORACFIT_USO_DIR": str(tmp / "uso"),
            "ORACFIT_USAGE_OBS": str(tmp / "observations.jsonl"), "ORACFIT_NTFY_TOPIC": "",
        }
        env["TMPDIR"] and pathlib.Path(env["TMPDIR"]).mkdir()
        dispatch = subprocess.run(["bash", str(DISPATCH), "fake/model", str(tmp / "spec.md"), TASK],
                                  cwd=work, env=env, capture_output=True, text=True, timeout=60)
        if dispatch.returncode != 0:
            print("HARNESS: dispatch.sh refused the spec:", dispatch.stdout, dispatch.stderr)
            return 2
        pid = int((tmp / "pids" / f"dispatch-{TASK}.pid").read_text())
        deadline = time.time() + 40
        while time.time() < deadline:
            try:
                os.kill(pid, 0)
                alive = True
            except OSError:
                alive = False
            if not alive and not finalizer_alive(TASK):
                break
            time.sleep(0.2)
        time.sleep(1.0)
        ledger = tmp / "ledger" / "ledger.jsonl"
        rows = [json.loads(line) for line in ledger.read_text().splitlines()] if ledger.exists() else []
        if len(rows) == 1 and rows[0]["runner_exit"] == "0" and rows[0]["oracle_status"] == "passou":  # english-ok: value the ledger stores
            return 0
        print("BUG SHOWN: expected one ledger row with runner_exit=0 and oracle_status=passou for a finished run, "  # english-ok: value the ledger stores
              f"got {len(rows)} ledger rows (the finalizer died on the optional 'expected exit' grep; "
              f"run_finished events: {count_events(work)})")
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def count_events(work):
    events = work / ".dispatch" / "logs" / "events.jsonl"
    if not events.exists():
        return 0
    return sum(1 for line in events.read_text().splitlines() if '"run_finished"' in line)


if __name__ == "__main__":
    sys.exit(main())
