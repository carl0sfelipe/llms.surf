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

expected = "grep -q done out.txt"
with tempfile.TemporaryDirectory() as td:
    md = Path(td) / "legacy-task.md"
    md.write_text(
        "---\n"
        "task_class: COPY\n"
        "---\n"
        "# Legacy task\n\n"
        "## Oracle\n\n"
        f"- command: {expected}\n\n"
        "## Example output\n\n"
        "```text\n"
        "done\n"
        "```\n",
        encoding="utf-8",
    )
    bp = schema.load_spec(md)
    got = bp.oracle.command

if got == expected:
    sys.exit(0)

print(
    f"BUG SHOWN: expected wrap_markdown/load_spec oracle.command to be {expected!r} from the Oracle section, "
    f"got {got!r} (the fenced block from a later section instead of the declared command)"
)
sys.exit(1)
