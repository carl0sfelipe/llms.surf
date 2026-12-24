#!/usr/bin/env python3
"""Proof for finding failed-salvage-reveals-models.

What goes wrong for the user (bin/arena_orchestrator.py, the `salvage` command of
main): when a salvage attempt FAILS the tournament is still undecided (status
stays `salvage`), yet the command answers with reveal_view: the full state with
every entrant's model name. docs/arena.md: "Model names appear only once the
tournament is `decided`" and `pick` is blind. The judge who is salvaging, and
still has labels to choose from, is told who wrote what.

Everything runs offline through the real CLI in a temporary folder: one external
answer that fails the oracle, close -> salvage, then a salvage attempt that
still fails.
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "bin" / "arena_orchestrator.py"
STILL_FAILING = "=== FILE: src/example.ts ===\nexport const oldName = 2;\n=== END ==="
MODEL_NAME = "secret-model-x"


def run_cli(tmp: Path, *args: str) -> tuple[int, dict]:
    proc = subprocess.run([sys.executable, "-B", str(CLI), "--arena-dir", str(tmp / "arena"),
                           "--telemetry-dir", str(tmp / "telemetry"), *args],
                          capture_output=True, text=True, timeout=60)
    try:
        return proc.returncode, json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return proc.returncode, {"raw": (proc.stdout + proc.stderr)[-400:]}


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="proof-salvage-reveal-"))
    try:
        (tmp / "repo" / "src").mkdir(parents=True)
        (tmp / "repo" / "src/example.ts").write_text("export const oldName = 1;\n")
        (tmp / "tf").mkdir()
        (tmp / "tf/spec.json").write_text(json.dumps({
            "id": "rename", "task_class": "MECANICO_TRANSFORM",
            "backend_contract": {"files": ["src/example.ts"]},
            "oracle": {"command": "grep -q newName src/example.ts"}}))
        future = "2099-01-01T00:00:00Z"
        (tmp / "tf/t1.json").write_text(json.dumps({"id": "t1", "spec": "spec.json", "workdir": "../repo", "tracks": [
            {"name": "arena-ai", "kind": "external", "deadline": future},
            {"name": "human", "kind": "human", "deadline": future}]}))

        code, out = run_cli(tmp, "open", str(tmp / "tf/t1.json"))
        if code or out.get("event") != "arena_tournament_opened":
            print(f"open failed: exit {code}: {out}")
            return 2
        (tmp / "arena/t1/inbox/arena-ai" / f"{MODEL_NAME}.txt").write_text(STILL_FAILING)
        run_cli(tmp, "ingest", "t1")
        code, closed = run_cli(tmp, "close", "t1")
        print(f"close: exit {code}, status {closed.get('status')}, salvage_queue {closed.get('salvage_queue')}, "
              f"model name in the blind close output: {MODEL_NAME in json.dumps(closed)}")
        (tmp / "edit.txt").write_text(STILL_FAILING)
        code, out = run_cli(tmp, "salvage", "t1", "A", "--answer-file", str(tmp / "edit.txt"), "--by", "human")
        revealed = [entrant.get("model") for entrant in out.get("entrants") or []]
        print(f"salvage: exit {code}, status {out.get('status')}, salvaged {out.get('salvaged')}, "
              f"models in the output: {revealed}")

        if out.get("status") != "salvage":
            print(f"INCONCLUSIVE: the salvage attempt did not fail as planned: {out}")
            return 2
        if MODEL_NAME in json.dumps(out):
            print(f"BUG SHOWN: expected the output of a FAILED salvage (tournament still undecided, status salvage) "
                  f"to stay blind like close and status, got the model name of label A revealed: {MODEL_NAME}")
            return 1
        print("OK: a failed salvage keeps the tournament blind")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
