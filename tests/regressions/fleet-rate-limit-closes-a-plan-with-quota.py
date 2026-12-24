"""A plan that refuses many calls at once but still has quota must never be closed as "ran out".

On 2026-12-23 two fleets shared one account: after four waits the second one closed the lane with the
plan at 10%, and three items that had not even started failed with "no plan left". Real file: dispatch-fleet.py.
"""
import importlib.util
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("fleet_under_test", ROOT / "bin/dispatch-fleet.py")
fleet = importlib.util.module_from_spec(spec)
sys.modules["fleet_under_test"] = fleet
spec.loader.exec_module(fleet)

calls = []
with tempfile.TemporaryDirectory() as tmp:
    base = pathlib.Path(tmp)
    work = base / "work"
    work.mkdir()
    (base / "log").write_text("")
    (work / "a.txt").write_text("base\n")
    subprocess.run(["git", "init", "-q"], cwd=work, check=True)
    fleet.git(work, "add", "-A")
    fleet.git(work, "commit", "-qm", "base")
    item = {"name": "it", "lane": "glm", "attempts": 3, "work": work, "dir": base, "spec_path": work / "a.txt", "fingerprint": "x"}

    def refused_until(limit):
        def fake(*_args):
            calls.append(1)
            return (0 if len(calls) > limit else fleet.RATE_LIMIT_EXIT), base / "log"
        return fake

    fleet.lane_use = lambda *_: 10.0
    fleet.time.sleep = lambda _seconds: None
    fleet.last_reason = lambda _log: None
    fleet.tokens = lambda _log: {}
    fleet.judge = lambda _item: (len(calls) > 6, "not done")
    closed = {}
    fleet.dispatch = refused_until(6)
    late = fleet.work_on(item, {"glm": {}}, closed, {})
    calls.clear()
    fleet.dispatch = refused_until(10 ** 6)
    fleet.judge = lambda _item: (False, "not done")
    never = fleet.work_on(item, {"glm": {}}, closed, {})
if late["passed"] and not never["passed"] and len(calls) < 50 and not closed:
    print("OK: a crowded plan waits, and only the item gives up")
    sys.exit(0)
print(f"BUG SHOWN: expected the plan to stay open and the late item to pass, got passed={late['passed']} closed={closed}")
sys.exit(1)
