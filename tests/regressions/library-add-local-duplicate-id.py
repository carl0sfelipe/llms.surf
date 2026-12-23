#!/usr/bin/env python3
import json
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

with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    lib_root = tmp / "library"
    first = tmp / "one.json"
    first.write_text(json.dumps({"id": "dup-id", "task_class": "COPY"}), encoding="utf-8")
    second = tmp / "two.yaml"
    second.write_text("id: dup-id\ntask_class: COPY\n", encoding="utf-8")

    lib.add_local(first, lib_root)
    second_refused = False
    try:
        lib.add_local(second, lib_root)
    except lib.LibraryError:
        second_refused = True

    broken = None
    try:
        lib.resolve("dup-id", lib_root)
        lib.list_specs("community", lib_root)
    except lib.LibraryError as exc:
        broken = str(exc)

if broken is None:
    sys.exit(0)

print(
    f"BUG SHOWN: expected resolve('dup-id') and list_specs('community') to keep working after add_local "
    f"(second add refused cleanly={second_refused}), got LibraryError breaking the whole library: {broken}"
)
sys.exit(1)
