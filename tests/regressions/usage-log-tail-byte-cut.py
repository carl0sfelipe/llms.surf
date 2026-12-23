#!/usr/bin/env python3
"""Proof: bin/emit-usage-feedback.sh caps the log tail at 4000 BYTES, so the cap
can land inside a multi-byte UTF-8 character. The row then fails to decode in
the checker, the rejected-row writer fails the same way, and the usage row is
lost while the writer prints its success line and exits 0.

The log itself is ASCII-only: the split character is the U+21B5 the writer
itself puts in place of each newline (3 bytes in UTF-8).
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

NAME = "emit-usage-feedback.sh"


def repo_root() -> pathlib.Path:
    for p in pathlib.Path(__file__).resolve().parents:
        if (p / "bin" / NAME).is_file():
            return p
    sys.exit(f"repo root with bin/{NAME} not found above this proof")


WRITER = repo_root() / "bin" / NAME

work = pathlib.Path(tempfile.mkdtemp(prefix="usage-tail-cut."))
try:
    logs, usage, uso = work / "logs", work / "usage", work / "uso"
    for d in (logs, usage, uso):
        d.mkdir()
    task = "tail-byte-cut"
    # 3998 ASCII bytes, then the newline: the writer turns the newline into a
    # 3-byte character that occupies bytes 3999..4001, so byte 4000 is its
    # second byte and `head -c 4000` cuts the character in half.
    (logs / f"dispatch-{task}.log").write_bytes(b"a" * 3998 + b"\nsecond line of the log\n")

    env = dict(os.environ)
    # A UTF-8 locale decodes stdin strictly (the default en_US.UTF-8 of the dev
    # box); pin it so the proof does not depend on the locale of the machine.
    env["PYTHONIOENCODING"] = "utf-8:strict"
    env.update(LOG_DIR=str(logs), ORACFIT_USAGE_DIR=str(usage),
               ORACFIT_USO_DIR=str(uso), DISPATCH_USAGE_FEEDBACK="1")
    proc = subprocess.run(["bash", str(WRITER), "--source", "test", "--task", task,
                           "--result", "failed", "--mode", "1", "--exit-code", "1"],
                          capture_output=True, text=True, errors="replace", env=env, timeout=60)

    kept = (usage / "usage.jsonl").read_text(encoding="utf-8", errors="replace") \
        if (usage / "usage.jsonl").exists() else ""
    rejected = (usage / "usage.jsonl.rejected").read_text(encoding="utf-8", errors="replace") \
        if (usage / "usage.jsonl.rejected").exists() else ""
    row_kept = f'"task":"{task}"' in kept
    row_rejected = task in rejected
    if row_kept or row_rejected:
        sys.exit(0)
    tail = (proc.stdout + proc.stderr)[-200:].replace("\n", " | ")
    print(f"BUG SHOWN: expected the usage row of task {task} in usage.jsonl "
          f"(or its copy in usage.jsonl.rejected), got the row in neither file "
          f"while the writer exited {proc.returncode} and printed its success line; "
          f"writer output: {tail}")
    sys.exit(1)
finally:
    shutil.rmtree(work, ignore_errors=True)
