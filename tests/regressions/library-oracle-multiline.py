#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIB_PATH = ROOT / "bin" / "lib_spec_library.py"

spec = importlib.util.spec_from_file_location("lib_spec_library", LIB_PATH)
lib = importlib.util.module_from_spec(spec)
sys.modules["lib_spec_library"] = lib
spec.loader.exec_module(lib)
relay = sys.modules["lib_spec_relay"]

with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    work = tmp / "work"
    (work / "src").mkdir(parents=True)
    (work / "src" / "example.ts").write_text("export const oldName = 1;\n", encoding="utf-8")
    lib_root = tmp / "library"

    command = "grep -q 'newName' src/example.ts\necho \"done checking\""
    full_rc = subprocess.run(["bash", "-c", command], cwd=work, capture_output=True, timeout=10).returncode

    spec_path = tmp / "multi-oracle.json"
    spec_path.write_text(json.dumps({
        "id": "multi-oracle",
        "task_class": "COPY",
        "library_source": "relay",
        "oracle": {"command": command},
    }, indent=2), encoding="utf-8")
    bundle = relay.seal(spec_path, "proof-passphrase", iterations=relay.MIN_ITERATIONS)
    entry, _ = lib.receive(bundle, "proof-passphrase", lib_root)

    result = lib.review(entry.id, lib_root, work)
    approved = False
    try:
        lib.approve(entry.id, lib_root)
        approved = True
    except lib.ReviewRefused:
        approved = False

if full_rc == 0 and not result.oracle_ok and not approved:
    sys.exit(0)

if approved and full_rc == 0:
    print(
        f"BUG SHOWN: expected review and approve to refuse the multi-line oracle because the full "
        f"command exits {full_rc} (already passes) before any work is done, got oracle_ok={result.oracle_ok} "
        f"and the spec approved into local (only the first line {command.splitlines()[0]!r} was checked)"
    )
else:
    print(
        f"BUG SHOWN: expected review oracle_ok to reflect the full multi-line command, "
        f"got oracle_ok={result.oracle_ok} oracle_exit={result.oracle_exit} approved={approved}"
    )
sys.exit(1)
