#!/usr/bin/env python3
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
    md_path = tmp / "relay-md-spec.md"
    md_text = (
        "---\n"
        "id: relay-md-spec\n"
        "task_class: COPY\n"
        "oracle:\n"
        "  command: \"test -f out.txt\"\n"
        "---\n"
        "# Relayed legacy spec\n"
    )
    md_path.write_text(md_text, encoding="utf-8")
    bundle = relay.seal(md_path, "proof-passphrase", iterations=relay.MIN_ITERATIONS)

    error = None
    entry = None
    try:
        entry, _ = lib.receive(bundle, "proof-passphrase", tmp / "library")
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"

    stored_ok = entry is not None and entry.path.read_bytes() == md_text.encode("utf-8")

if entry is not None and error is None and stored_ok:
    sys.exit(0)

print(
    f"BUG SHOWN: expected lib.receive to accept a sealed .md spec into quarantine and store its bytes, "
    f"got {error or 'stored bytes mismatch'}"
)
sys.exit(1)
