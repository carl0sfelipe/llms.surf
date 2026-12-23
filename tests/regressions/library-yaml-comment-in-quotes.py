#!/usr/bin/env python3
import sys
import tempfile

sys.dont_write_bytecode = True
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "bin" / "lib_spec_schema.py"

spec = importlib.util.spec_from_file_location("lib_spec_schema", SCHEMA_PATH)
schema = importlib.util.module_from_spec(spec)
sys.modules["lib_spec_schema"] = schema
spec.loader.exec_module(schema)

expected = 'grep -q "a # b" out.txt'
with tempfile.TemporaryDirectory() as td:
    path = Path(td) / "quoted-hash.yaml"
    path.write_text(
        "id: quoted-hash\n"
        "task_class: COPY\n"
        "oracle:\n"
        f"  command: '{expected}'\n",
        encoding="utf-8",
    )
    bp = schema.load_spec(path)
    got = bp.oracle.command

if got == expected:
    sys.exit(0)

print(
    f"BUG SHOWN: expected oracle.command to keep the quoted ' #' text {expected!r}, "
    f"got {got!r} because parse_yaml_subset cut the line at ' #' inside quotes"
)
sys.exit(1)
