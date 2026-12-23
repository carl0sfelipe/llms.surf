#!/usr/bin/env python3
# english-ok-begin: the proof quotes the Portuguese text the tool reads or prints
"""Proof: running `oracfit-usage-json.py repair --in-place` a second time on the
same base destroys what the first run kept aside. The quarantine file
`<file>.unrecoverable` is deleted and `<file>.bak` is overwritten with the
already repaired content, so a row the first run quarantined is in no file
any more. docs/TELEMETRY.md: "Rodar o reparo sobre a saída já reparada não
muda nada" and "Nenhuma linha some em silêncio".
"""
import pathlib
import shutil
import subprocess
import sys
import tempfile

NAME = "oracfit-usage-json.py"


def repo_root() -> pathlib.Path:
    for p in pathlib.Path(__file__).resolve().parents:
        if (p / "bin" / NAME).is_file():
            return p
    sys.exit(f"repo root with bin/{NAME} not found above this proof")


TOOL = repo_root() / "bin" / NAME

work = pathlib.Path(tempfile.mkdtemp(prefix="repair-quarantine."))
try:
    base = work / "usage.jsonl"
    quarantine = work / "usage.jsonl.unrecoverable"
    backup = work / "usage.jsonl.bak"
    good = '{"ts":"2026-01-01T00:00:00Z","source":"test","task":"one","result":"ok"}\n'
    bad = '{"ts":"2026-01-02T00:00:00Z","source":"test","task":"two","result":"ok"\n'

    def repair(*flags):
        return subprocess.run([sys.executable, "-B", str(TOOL), "repair", str(base), *flags],
                              capture_output=True, text=True, timeout=60)

    base.write_text(good + bad, encoding="utf-8")
    first = repair("--in-place")
    if first.returncode != 0 or not quarantine.exists() or quarantine.read_text(encoding="utf-8") != bad:
        sys.exit(f"fixture error: the first repair did not quarantine the broken row: {first.stdout} {first.stderr}")

    # The next repair of the same base (the append-only usage file is repaired
    # again later; nothing new is broken this time).
    second = repair("--in-place")

    survivors = [f.name for f in (base, backup, quarantine)
                 if f.exists() and '"task":"two"' in f.read_text(encoding="utf-8", errors="replace")]
    if survivors:
        sys.exit(0)
    print(f"BUG SHOWN: expected the row quarantined by the first repair to still exist after a "
          f"second `repair --in-place` (report: {second.stdout.strip()}), got "
          f"{'deleted' if not quarantine.exists() else 'rewritten'} {quarantine.name} and "
          f"{backup.name} overwritten with the clean file - the row is in no file")
    sys.exit(1)
finally:
    shutil.rmtree(work, ignore_errors=True)

# english-ok-end
