#!/usr/bin/env python3
"""Proof: bin/oracfit-acao.py refuses `done` on a snoozed action, so it comes back as a ghost.

The owner clicks the "remind me tomorrow" button (snooze 24 h) on an action, then does the thing
and tells the agent. The agent runs `acao done <id>`: exit 2 with the "nonexistent or already
closed" message, nothing is written, and the action reappears as open in the GUI when the snooze
ends. The CLI offers no way to close a snoozed action. Expected: done closes a snoozed action and it stays closed after the snooze.
Exits 1 printing one 'BUG SHOWN: expected ..., got ...' line when the bug reproduces, 0 when fixed.
"""
import importlib.util
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "bin" / "oracfit-acao.py"


def acao(actions: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(CLI), "--file", str(actions), *args],
        capture_output=True, text=True, timeout=30)


def open_after_two_hours(mod, actions: Path) -> list[str]:
    """Ids still open once the snooze is over (clock moved two hours ahead)."""
    real_datetime = mod.datetime

    class Later(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return real_datetime.now(tz) + timedelta(hours=2)

    mod.datetime = Later
    try:
        return sorted(mod.replay(actions))
    finally:
        mod.datetime = real_datetime


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="acao-snoozed-") as tmp_s:
        actions = Path(tmp_s) / "actions.jsonl"
        added = acao(actions, "add", "rotate-key", "--title", "Rotate the key", "--plain",
                     "Generate a new key before Friday.", "--command", "rotate-key")
        snoozed = acao(actions, "snooze", "rotate-key", "1")
        if added.returncode != 0 or snoozed.returncode != 0:
            print(f"setup failed: add={added.returncode} snooze={snoozed.returncode} "
                  f"{snoozed.stderr or added.stderr}", file=sys.stderr)
            return 2

        done = acao(actions, "done", "rotate-key")
        if done.returncode == 0:
            spec = importlib.util.spec_from_file_location("oracfit_acao_proof", CLI)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            still_open = open_after_two_hours(mod, actions)
            if "rotate-key" not in still_open:
                print("OK: done closes a snoozed action and it stays closed")
                return 0
            print(f"BUG SHOWN: expected a snoozed action closed with done to stay closed, got it open "
                  f"again after the snooze (open: {still_open})")
            return 1

        print(
            "BUG SHOWN: expected `done` on a snoozed action to close it (exit 0), got exit "
            f"{done.returncode}: {(done.stderr or done.stdout).strip().splitlines()[-1] if (done.stderr or done.stdout).strip() else ''}"
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
