"""Waste alerts: what is lost, until when, what fits, and no repeated notice. No network, invented numbers."""
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bin"))
import lib_waste as w  # noqa: E402

NOW = datetime(2026, 5, 6, 18, 0, tzinfo=timezone.utc)  # a Wednesday, 15:00 at UTC-3
TZ = timezone(timedelta(hours=-3))
SECS = {"5h": 18000, "weekly": 604800, "monthly": 2592000}


def iso(hours):
    return (NOW + timedelta(hours=hours)).isoformat()


def entry(plan="zai", age_min=1, status="ready", stale=False, **windows):
    """windows: short=(used %, hours to the reset), weekly=..., monthly=..."""
    names = {"short": "5h", "weekly": "weekly", "monthly": "monthly"}
    return {"id": plan, "name": plan, "status": status, "stale": stale, "fetched_at": iso(-age_min / 60),
            "metrics": [{"label": f"gauge {i}", "percent": used, "reset_at": iso(h), "window_secs": SECS[names[k]]}
                        for i, (k, (used, h)) in enumerate(windows.items())]}


def build(*entries, resets=(), tasks=(), online=None, now=NOW):
    return w.build({"entries": list(entries)}, list(resets), now, tasks=tasks, online=online)


def reset(kind="5h", hours=1.0, plan="zai", **kw):
    return {"provider": plan, "kind": kind, "expires_at": iso(hours), **kw}


def task(id="t1", minutes=30, plans=("zai",), **kw):
    return {"id": id, "title": f"Task {id}", "plans": list(plans), "minutes": minutes, "machine": "", "approved": True, "state": "ready", **kw}


class Windows(unittest.TestCase):
    def test_short_window_about_to_be_lost(self):
        [a] = build(entry(short=(67, 1), weekly=(13, 160)))
        self.assertEqual((a["plan"], a["kind"], a["window"], a["level"], a["left_pct"], a["minutes_left"], a["action"], a["source"], a["stale"], a["task"]),
                         ("zai", "window", "5h", "first", 33, 60, "spend", "meter", False, None))
        self.assertEqual(datetime.fromisoformat(a["deadline"].replace("Z", "+00:00")), NOW + timedelta(hours=1))

    def test_last_notice(self):
        self.assertEqual(build(entry(short=(67, 0.5), weekly=(13, 160)))[0]["level"], "last")

    def test_limits_of_the_short_window(self):
        self.assertTrue(build(entry(short=(80, 1.5), weekly=(13, 160))))
        self.assertEqual(build(entry(short=(81, 1.5), weekly=(13, 160))), [])
        self.assertEqual(build(entry(short=(50, 1.6), weekly=(13, 160))), [])

    def test_short_window_is_a_saving_when_the_week_is_what_runs_out(self):
        self.assertEqual(build(entry(short=(20, 1), weekly=(91, 100))), [])
        self.assertEqual(build(entry(short=(20, 1), weekly=(60, 100))), [])  # 60% in 68 h: dry long before the reset
        self.assertTrue(build(entry(short=(20, 1), weekly=(30, 100))))       # 30% in 68 h: 74% at the reset

    def test_first_day_of_a_week_proves_no_pace(self):
        self.assertTrue(build(entry(short=(20, 1), weekly=(40, 150))))

    def test_week_and_month(self):
        [a] = build(entry("copilot", monthly=(47, 50)))
        self.assertEqual((a["window"], a["level"], a["left_pct"]), ("monthly", "first", 53))
        self.assertEqual(build(entry("copilot", monthly=(47, 24)))[0]["level"], "last")
        self.assertEqual(build(entry("copilot", monthly=(47, 73))), [])
        self.assertEqual(build(entry("openai", weekly=(90, 24)))[0]["level"], "first")
        self.assertEqual(build(entry("openai", weekly=(91, 5))), [])
        self.assertEqual(build(entry("openai", weekly=(50, 6)))[0]["level"], "last")

    def test_one_alert_per_plan_the_nearest_deadline(self):
        got = build(entry(short=(50, 1), weekly=(50, 20)))
        self.assertEqual([(a["window"]) for a in got], ["5h"])

    def test_old_failed_or_past_reading_is_not_a_fact(self):
        for e in (entry(age_min=31, short=(50, 1)), entry(stale=True, short=(50, 1)), entry(status="error", short=(50, 1)), entry(short=(50, -0.1))):
            self.assertEqual(build(e), [])
        self.assertEqual(w.build(None, [], NOW), [])
        self.assertEqual(w.build({"entries": [None, {}, {"id": "x", "status": "ready", "metrics": [{"label": "y"}]}]}, [None, {}], NOW), [])

    def test_side_gauges_are_ignored(self):
        e = entry(monthly=(10, 20))
        e["metrics"][0]["label"] = "MCP tools (monthly)"
        self.assertEqual(build(e), [])


class Resets(unittest.TestCase):
    def test_reset_wins_and_carries_the_window(self):
        [a] = build(entry(short=(67, 2), weekly=(13, 160)), resets=[reset(hours=1)])
        self.assertEqual((a["kind"], a["window"], a["level"], a["left_pct"], a["refill_pct"], a["action"], a["minutes_left"]),
                         ("reset", "5h", "first", 33, 67, "spend_then_use", 60))

    def test_use_now(self):
        full = entry(short=(95, 2), weekly=(13, 160))
        self.assertEqual(build(full, resets=[reset(hours=2)])[0]["action"], "use_now")
        a = build(entry(short=(67, 2), weekly=(13, 160)), resets=[reset(hours=0.5)])[0]
        self.assertEqual((a["level"], a["action"]), ("last", "use_now"))

    def test_limits(self):
        e = entry(short=(10, 4), weekly=(13, 160))
        self.assertTrue(build(e, resets=[reset(hours=3)]))
        self.assertEqual(build(e, resets=[reset(hours=3.1)]), [])
        self.assertEqual(build(e, resets=[reset(hours=-0.1)]), [])
        a = build(e, resets=[reset("weekly", 24)])[0]
        self.assertEqual((a["window"], a["level"], a["refill_pct"], a["left_pct"]), ("weekly", "first", 13, 87))
        self.assertEqual(build(e, resets=[reset("weekly", 2)])[0]["level"], "last")
        self.assertEqual(build(e, resets=[reset("weekly", 25)]), [])

    def test_without_a_reading_the_reset_still_speaks(self):
        for entries in ([], [entry(age_min=90, short=(67, 2))]):
            [a] = build(*entries, resets=[reset(source="owner")])
            self.assertEqual((a["source"], a["stale"], a["left_pct"], a["refill_pct"], a["action"]), ("owner", True, None, None, "use_now"))

    def test_the_meter_wins_over_the_same_reset_told_by_the_owner(self):
        rows = [reset(hours=1.1, source="owner"), reset(hours=1)]
        [a] = build(entry(short=(67, 2)), resets=rows)
        self.assertEqual((a["source"], a["minutes_left"]), ("meter", 60))
        [a] = build(entry(short=(67, 2)), resets=[reset(hours=1, source="owner"), reset(hours=2)])
        self.assertEqual((a["source"], a["minutes_left"]), ("owner", 60))

    def test_last_notices_come_first(self):
        got = build(entry(short=(67, 1), weekly=(13, 160)), entry("copilot", monthly=(47, 20)), resets=[reset("weekly", 20, "openai")])
        self.assertEqual([(a["plan"], a["level"]) for a in got], [("copilot", "last"), ("zai", "first"), ("openai", "first")])


class Tasks(unittest.TestCase):
    def pick(self, *tasks, used=67, hours=1.0, **kw):
        t = build(entry(short=(used, hours), weekly=(13, 160)), tasks=tasks, **kw)[0]["task"]
        return t and t["id"]

    def test_the_first_that_fits_in_the_owners_order(self):
        self.assertEqual(self.pick(task("long", 56), task("b", 55), task("c", 5)), "b")

    def test_only_what_was_approved_and_waits(self):
        for bad in (task(approved=False), task(approved="yes"), task(approved=None), task(state="running"), task(state="done"), task(plans=("openai",)), task(minutes=None), {}):
            self.assertIsNone(self.pick(bad), bad)

    def test_share_of_the_window(self):
        self.assertIsNone(self.pick(task(pct=34)))
        self.assertEqual(self.pick(task(pct=33)), "t1")

    def test_machine_has_to_be_on(self):
        t = task(machine="box")
        self.assertIsNone(self.pick(t))
        self.assertIsNone(self.pick(t, online={"other"}))
        self.assertEqual(self.pick(t, online={"box"}), "t1")


class Text(unittest.TestCase):
    def test_loss_first_and_short(self):
        a = build(entry(short=(67, 1), weekly=(13, 160)), tasks=[task(title="x" * 300)])[0]
        s = w.text(a, TZ)
        self.assertLess(s.index("33%"), s.index("16h00"))
        self.assertLessEqual(len(s), 160)
        self.assertNotIn("—", s)
        self.assertIn("(30 min)", s)

    def test_nothing_fits_and_no_invented_number(self):
        a = build(entry(short=(67, 1), weekly=(13, 160)))[0]
        self.assertIn("Nenhuma tarefa aprovada cabe", w.text(a, TZ))  # english-ok
        a = build(resets=[reset(source="owner")])[0]
        self.assertNotRegex(w.text(a, TZ), r"%|None")


class Fresh(unittest.TestCase):
    Q = ("23:00", "07:00")

    def alerts(self, hours, used=67, now=NOW, plan="zai"):
        e = entry(plan, short=(used, hours), weekly=(13, 160))
        e["fetched_at"] = now.isoformat()
        return build(e, now=now)

    def test_two_notices_per_cycle(self):
        told, st = w.fresh(self.alerts(1.4), {}, NOW, self.Q, TZ)
        self.assertEqual(len(told), 1)
        later = NOW + timedelta(minutes=15)
        told, st = w.fresh(self.alerts(1.4, used=70, now=later), st, later, self.Q, TZ)
        self.assertEqual(told, [])
        later = NOW + timedelta(minutes=60)
        told, st = w.fresh(self.alerts(1.4, now=later), st, later, self.Q, TZ)
        self.assertEqual([a["level"] for a in told], ["last"])
        told, st = w.fresh(self.alerts(1.4, now=later), st, later, self.Q, TZ)
        self.assertEqual(told, [])

    def test_meter_jitter_is_the_same_cycle_and_a_new_window_is_not(self):
        _, st = w.fresh(self.alerts(1.0), {}, NOW, self.Q, TZ)
        self.assertEqual(w.fresh(self.alerts(1.2), st, NOW, self.Q, TZ)[0], [])
        later = NOW + timedelta(hours=5)
        self.assertEqual(len(w.fresh(self.alerts(6.0, now=later), st, later, self.Q, TZ)[0]), 1)

    def test_quiet_hours_tell_nothing_and_forget_nothing(self):
        night = datetime(2026, 5, 7, 9, 0, tzinfo=timezone.utc)  # 06:00 at UTC-3
        h = (night - NOW).total_seconds() / 3600
        told, st = w.fresh(self.alerts(h + 1.4, now=night), {}, night, self.Q, TZ)
        self.assertEqual(told, [])
        morning = night + timedelta(minutes=61)
        self.assertEqual(len(w.fresh(self.alerts(h + 1.4, now=morning), st, morning, self.Q, TZ)[0]), 1)

    def test_state_is_plain_and_does_not_grow(self):
        import json
        _, st = w.fresh(self.alerts(1), {"old|window|5h|first": iso(-200)}, NOW, self.Q, TZ)
        self.assertEqual(json.loads(json.dumps(st)), st)
        self.assertNotIn("old|window|5h|first", st)
        self.assertEqual(len(st), 1)

    def test_key_is_stable_for_the_page(self):
        a, b = self.alerts(1.0)[0]["key"], self.alerts(1.0, used=70)[0]["key"]
        self.assertEqual(a, b)
        self.assertTrue(re.fullmatch(r"[0-9a-f]{12}", a))


if __name__ == "__main__":
    unittest.main()
