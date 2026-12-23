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

with tempfile.TemporaryDirectory() as td:
    path = Path(td) / "pub.yaml"
    path.write_text(
        'id: pub\nversion: "1"\n'
        "publish:\n"
        "  requires: human_approval\n"
        "stages:\n"
        "  - role: run\n"
        "    command: echo hi\n",
        encoding="utf-8",
    )
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            loader.validate(str(path))
            rc = 0
        except SystemExit as exc:
            rc = exc.code
    messages = (out.getvalue() + err.getvalue()).strip()

if rc == 0:
    sys.exit(0)

print(
    f"BUG SHOWN: expected validate to accept mode with allowed root 'publish' mapping "
    f"(publish.requires: human_approval), got exit {rc}: {messages!r}"
)
sys.exit(1)
