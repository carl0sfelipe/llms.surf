#!/usr/bin/env python3
"""lib_pacing_sources._record_sample drops every other plan's samples when one line is torn.

The samples file is shared by GLM, Copilot and the prepaid balance, and it is rewritten in place
(path.write_text) while other processes (the panel sampler, pace-advice.py) may be reading it.
A reader that catches the file mid-write sees a cut last line. On the next _record_sample the
list comprehension raises on that line, `rows` becomes [], and the file is rewritten with only the
new sample: the history of every other source is gone (their burn rates turn into "measuring").
"""
import json
import os
import importlib.util
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin"))
spec = importlib.util.spec_from_file_location("lib_pacing_sources", Path(__file__).resolve().parents[2] / "bin" / "lib_pacing_sources.py")
lib_pacing_sources = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lib_pacing_sources)
ps = lib_pacing_sources

with tempfile.TemporaryDirectory() as tmp:
    os.environ["XDG_CACHE_HOME"] = tmp
    path = ps.samples_path()
    path.parent.mkdir(parents=True)
    good = [{"src": "glm", "w": "weekly", "reset": "R1", "used": 40.0, "t": "2026-12-21T16:00:00Z"},
            {"src": "glm", "w": "weekly", "reset": "R1", "used": 48.0, "t": "2026-12-21T17:00:00Z"}]
    torn = '{"src": "balance", "w": "deepseek", "reset": "", "used": -5.0, "t": "2026-12-21T17:3'
    path.write_text("".join(json.dumps(r) + "\n" for r in good) + torn, encoding="utf-8")
    before = len(path.read_text(encoding="utf-8").splitlines())
    now = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)
    ps._record_sample("copilot", "monthly", 50.0, "2027-01-31T00:00:00Z", now)
    after = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    kept = [r for r in after if r.get("src") == "glm"]
    if len(kept) != 2:
        print(f"BUG SHOWN: expected the 2 valid glm samples kept when a torn line is read "
              f"(file had {before} lines), got {len(kept)} glm samples and {len(after)} lines in all")
        sys.exit(1)
print("ok")
