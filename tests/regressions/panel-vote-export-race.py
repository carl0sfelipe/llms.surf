#!/usr/bin/env python3
# english-ok-begin: data files of the panel keep Portuguese keys
"""Proof: two processes recording votes on the same ORACFIT_VOTES_DIR lose a vote in votos-export.jsonl.

Loads the real lib_votes.py from bin/ in separate worker processes. One process has a small delay
right before its os.replace of votos-export.jsonl (its snapshot of votos.jsonl was already read inside
export_votes); meanwhile the other process completes a whole record_vote and its own export. The first
process then replaces votos-export.jsonl with its stale snapshot, dropping the second vote from the
export even though both votes are in votos.jsonl.

Exits 1 printing one 'BUG SHOWN: expected ..., got ...' line when the bug reproduces, 0 when fixed.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BIN_DIR = ROOT / "bin"
VOTES_MODULE = BIN_DIR / "lib_votes.py"


def run_worker(choice: str, tag: str, slow: bool) -> None:
    if str(BIN_DIR) not in sys.path:
        sys.path.insert(0, str(BIN_DIR))
    import lib_votes

    assert Path(lib_votes.__file__).resolve() == VOTES_MODULE.resolve()
    real_replace = os.replace
    state = {"slowed": False}

    def maybe_slow_replace(src, dst):
        if slow and not state["slowed"] and Path(dst).name == lib_votes.EXPORT_FILE:
            state["slowed"] = True
            (Path(os.environ["RACE_TMP"]) / "slow_at_replace").write_text("1")
            time.sleep(0.6)
        return real_replace(src, dst)

    os.replace = maybe_slow_replace
    lib_votes.record_vote(None, "r1", choice, {"A": 8, "B": 5}, f"comment-{tag}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="vote-race-") as tmp_s:
        tmp = Path(tmp_s)
        vdir = tmp / "votes"
        mdir = vdir / "media"
        mdir.mkdir(parents=True)
        for name in ("a.mp3", "b.mp3"):
            (mdir / name).write_bytes(b"ID3\x03\x00" + b"\x00" * 256)
        rounds = [{
            "id": "r1", "pergunta": "Qual voz?",
            "opcoes": [
                {"id": "A", "label": "Voz A", "arquivo": str(mdir / "a.mp3")},
                {"id": "B", "label": "Voz B", "arquivo": str(mdir / "b.mp3")},
            ],
        }]
        (vdir / "rodadas.json").write_text(json.dumps(rounds), encoding="utf-8")

        base_env = dict(os.environ)
        base_env.update({
            "ORACFIT_VOTES_DIR": str(vdir),
            "ORACFIT_MEDIA_DIRS": "",
            "PYTHONDONTWRITEBYTECODE": "1",
            "RACE_TMP": str(tmp),
            "HOME": str(tmp),
        })
        base_env.pop("ORACFIT_VOTES_HOOK", None)

        p1 = subprocess.Popen(
            [sys.executable, "-B", str(Path(__file__).resolve()), "--worker", "A", "p1", "1"],
            env={**base_env}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        p2 = None
        try:
            marker = tmp / "slow_at_replace"
            deadline = time.time() + 15
            while time.time() < deadline and not marker.exists() and p1.poll() is None:
                time.sleep(0.02)
            if not marker.exists():
                out1, err1 = p1.communicate(timeout=10)
                print(f"setup failed: slow worker never reached replace: {err1 or out1}", file=sys.stderr)
                return 2

            p2 = subprocess.Popen(
                [sys.executable, "-B", str(Path(__file__).resolve()), "--worker", "B", "p2", "0"],
                env={**base_env}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            out2, err2 = p2.communicate(timeout=25)
            out1, err1 = p1.communicate(timeout=25)
            if p1.returncode != 0 or p2.returncode != 0:
                print(f"worker error: p1={p1.returncode} {err1} p2={p2.returncode} {err2}",
                      file=sys.stderr)
                return 2

            votes_path = vdir / "votos.jsonl"
            export_path = vdir / "votos-export.jsonl"
            votes_lines = votes_path.read_text(encoding="utf-8").splitlines() if votes_path.exists() else []
            exp_lines = export_path.read_text(encoding="utf-8").splitlines() if export_path.exists() else []
            votes_doc = [json.loads(ln) for ln in votes_lines]
            exp_doc = [json.loads(ln) for ln in exp_lines]
            exp_comments = sorted(d.get("comentario") for d in exp_doc)

            if len(votes_lines) == 2 and len(exp_lines) == 2 and exp_comments == ["comment-p1", "comment-p2"]:
                return 0
            print(
                "BUG SHOWN: expected votos-export.jsonl to contain both recorded votes "
                f"(comments comment-p1 and comment-p2), got {len(exp_doc)} export line(s) "
                f"(comments {exp_comments}) while votos.jsonl holds {len(votes_doc)} vote(s)"
            )
            return 1
        finally:
            for proc in (p2, p1):
                if proc is not None and proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--worker":
        run_worker(sys.argv[2], sys.argv[3], sys.argv[4] == "1")
        sys.exit(0)
    sys.exit(main())
# english-ok-end
