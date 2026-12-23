#!/usr/bin/env python3
import io
import sys
import tempfile

sys.dont_write_bytecode = True
import importlib.util
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOADER_PATH = ROOT / "bin" / "lib-oracfit-mode-loader.py"

spec = importlib.util.spec_from_file_location("mode_loader", LOADER_PATH)
loader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(loader)

text = (
    'id: m\nversion: "1"\n'
    "stages:\n"
    "- role: run\n"
    "  command: echo hi\n"
)
parsed = loader._load_yaml(text)
stages = parsed.get("stages") if isinstance(parsed, dict) else None

# Also exercise validate() on a machine without PyYAML (fallback parser path).
saved_yaml = sys.modules.get("yaml", "absent")
sys.modules["yaml"] = None
rc = None
err_msg = ""
try:
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "m.yaml"
        path.write_text(text, encoding="utf-8")
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            try:
                loader.validate(str(path))
                rc = 0
            except SystemExit as exc:
                rc = exc.code
        err_msg = err.getvalue().strip()
finally:
    if saved_yaml == "absent":
        sys.modules.pop("yaml", None)
    else:
        sys.modules["yaml"] = saved_yaml

expected_stages = [{"role": "run", "command": "echo hi"}]
if stages == expected_stages and rc == 0:
    sys.exit(0)

print(
    f"BUG SHOWN: expected fallback parser (no PyYAML) to read top-level sequence at parent indent as "
    f"{expected_stages!r} and validate exit 0, got stages={stages!r} and validate exit {rc} ({err_msg})"
)
sys.exit(1)
