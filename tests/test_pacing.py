#!/usr/bin/env python3
"""Pacing Governor phase 1: contract, resilient reader, quota percentages/alerts, PI / ETA / zones."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))

import lib_cockpit as cc  # noqa: E402
import lib_delegations as dl  # noqa: E402
import lib_pacing as lp  # noqa: E402
import lib_pacing_sources as ps  # noqa: E402

NOW = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def win(limit, used, hours, rate=None, rate24=None, wid="w"):
    w = {"window_id": wid, "label": wid, "limit": limit, "used": used, "reset_at": iso(NOW + timedelta(hours=hours))}
    if rate is not None:
        w["burn_rate_1h"] = rate
    if rate24 is not None:
        w["burn_rate_24h"] = rate24
    return w


def sub(windows, policy="PACE_TO_RESET", reserve=0.0, cutoff=1.0, sid="s"):
    return {"id": sid, "label": sid, "policy": policy, "reserve_pct": reserve,
            "agent_cutoff_pct": cutoff, "windows": windows}


def patch_gh_fail(returncode=1, stdout=""):
    """Intercept `gh` subprocess calls only; every other command runs normally."""
    real = subprocess.run

    def fake(argv, *a, **k):
        if isinstance(argv, (list, tuple)) and argv and argv[0] == "gh":
            return subprocess.CompletedProcess(argv, returncode, stdout, "")
        return real(argv, *a, **k)

    subprocess.run = fake
    return real


class WindowMath(unittest.TestCase):
    def test_formulas(self):
        # limit 1000, reserve 10% -> useful 900 - 300 = 600; 10 h to reset -> target 60/h
        m = lp.window_metrics(win(1000, 300, 10, rate=60), 0.10, "PACE_TO_RESET", NOW)
        self.assertEqual(m["q_useful"], 600)
        self.assertEqual(m["v_target"], 60)
        self.assertEqual(m["pi"], 1.0)
        self.assertEqual(m["eta_hours"], 10)
        self.assertEqual(m["zone"], "green")
        self.assertFalse(m["dry_before_reset"])

    def test_zone_edges(self):
        for rate, zone in ((44.9, "blue"), (45, "green"), (63, "green"), (63.1, "yellow"),
                           (75, "yellow"), (75.1, "red")):
            m = lp.window_metrics(win(1000, 400, 10, rate=rate), 0.0, "PACE_TO_RESET", NOW)
            self.assertEqual(m["zone"], zone, (rate, m["pi"]))

    def test_rate_24h_is_per_day(self):
        m = lp.window_metrics(win(2400, 0, 24, rate24=2400), 0.0, "PACE_TO_RESET", NOW)
        self.assertEqual(m["v_now"], 100)
        self.assertEqual(m["pi"], 1.0)

    def test_zero_burn_is_blue_and_never_dry(self):
        m = lp.window_metrics(win(1000, 100, 10, rate=0), 0.0, "ZERO_DEPLETION", NOW)
        self.assertEqual(m["pi"], 0.0)
        self.assertIsNone(m["eta_hours"])
        self.assertEqual(m["zone"], "blue")

    def test_inside_the_reserve_is_red(self):
        m = lp.window_metrics(win(1000, 950, 10, rate=1), 0.10, "ZERO_DEPLETION", NOW)
        self.assertEqual(m["q_useful"], 0)
        self.assertIsNone(m["pi"])
        self.assertEqual(m["zone"], "red")
        self.assertEqual(m["eta_hours"], 0)

    def test_dry_before_reset_alarms_only_for_paced_policies(self):
        fast = win(1000, 0, 10, rate=200)  # dry in 5 h, reset in 10 h
        self.assertTrue(lp.window_metrics(fast, 0, "ZERO_DEPLETION", NOW)["alarm"])
        self.assertTrue(lp.window_metrics(fast, 0, "PACE_TO_RESET", NOW)["alarm"])
        burn = lp.window_metrics(fast, 0, "BURN_FAST", NOW)
        self.assertTrue(burn["dry_before_reset"])
        self.assertFalse(burn["alarm"])
        self.assertEqual(burn["zone"], "nitro")  # nitro tank: burning fast is the point
        self.assertEqual(lp.window_metrics(win(1000, 0, 10, rate=10), 0, "BURN_FAST", NOW)["zone"], "blue")

    def test_reset_in_the_past_waits_for_a_fresh_reading(self):
        m = lp.window_metrics(win(1000, 900, -1, rate=10), 0.0, "PACE_TO_RESET", NOW)
        self.assertTrue(m["reset_passed"])
        self.assertIsNone(m["pi"])
        self.assertEqual(m["zone"], "unknown")
        self.assertFalse(m["alarm"])

    def test_no_rate_gives_unknown(self):
        m = lp.window_metrics(win(1000, 100, 10), 0.0, "PACE_TO_RESET", NOW)
        self.assertIsNone(m["pi"])
        self.assertEqual(m["zone"], "unknown")


class SubscriptionMath(unittest.TestCase):
    def test_single_reset(self):
        s = lp.subscription_metrics(sub([win(1000, 400, 10, rate=60, wid="d")]), NOW)
        self.assertEqual(s["pi_effective"], 1.0)
        self.assertEqual(s["governing_window"], "d")
        self.assertEqual(s["zone"], "green")

    def test_mixed_reset_takes_the_worst_window(self):
        short = win(100, 50, 2, rate=40, wid="short_5h")      # useful 50, target 25/h -> PI 1.6 red
        weekly = win(1000, 100, 100, rate24=120, wid="weekly")  # 5/h vs 9/h -> PI 0.56 blue
        s = lp.subscription_metrics(sub([short, weekly]), NOW)
        self.assertEqual(s["governing_window"], "short_5h")
        self.assertEqual(s["pi_effective"], 1.6)
        self.assertEqual(s["zone"], "red")
        self.assertEqual([w["zone"] for w in s["windows"]], ["red", "blue"])

    def test_mixed_reset_weekly_governs_when_worse(self):
        short = win(100, 10, 2, rate=10, wid="short_5h")       # 10/h vs 45/h -> 0.22
        weekly = win(1000, 800, 50, rate24=240, wid="weekly")   # 10/h vs 4/h -> 2.5
        s = lp.subscription_metrics(sub([short, weekly]), NOW)
        self.assertEqual(s["governing_window"], "weekly")
        self.assertEqual(s["zone"], "red")

    def test_exhausted_window_governs_even_without_a_pi(self):
        short = win(100, 100, 2, rate=1, wid="short_5h")
        weekly = win(1000, 0, 50, rate24=240, wid="weekly")
        s = lp.subscription_metrics(sub([short, weekly]), NOW)
        self.assertEqual(s["governing_window"], "short_5h")
        self.assertEqual(s["zone"], "red")

    def test_agent_cutoff(self):
        s = lp.subscription_metrics(sub([win(100, 81, 10, rate=1)], cutoff=0.8), NOW)
        self.assertTrue(s["agent_blocked"])
        s = lp.subscription_metrics(sub([win(100, 79, 10, rate=1)], cutoff=0.8), NOW)
        self.assertFalse(s["agent_blocked"])

    def test_baseload_has_no_pace(self):
        s = lp.subscription_metrics(sub([], policy="UNLIMITED_BASELOAD"), NOW)
        self.assertEqual(s["zone"], "base")
        self.assertIsNone(s["pi_effective"])

    def test_prd_example(self):
        doc = json.loads((ROOT / "data" / "subscriptions.example.json").read_text())
        subs, errors = lp.validate(doc)
        self.assertEqual(errors, [])
        self.assertEqual(len(subs), 3)
        claude = lp.subscription_metrics(subs[0], datetime(2026, 12, 21, 18, 30, tzinfo=timezone.utc))
        short, weekly = claude["windows"]
        # PRD: 5h useful 1.08M-0.54M=540k over 2.5 h -> 216k/h target; 180k/h now -> PI 0.8333
        self.assertEqual(short["pi"], 0.8333)
        self.assertEqual(claude["governing_window"], "weekly")
        self.assertEqual(len(claude["windows"]), 2)


class QuotaStates(unittest.TestCase):
    """Real consumption, not pace: used/remaining percentages and 80%/100% alerts."""

    def test_remaining_pct_is_the_complement(self):
        m = lp.window_metrics(win(100, 40, 10), 0.0, "PACE_TO_RESET", NOW)
        self.assertEqual(m["used_pct"], 0.4)
        self.assertEqual(m["remaining_pct"], 0.6)

    def test_alerts_at_eighty_and_one_hundred_percent(self):
        self.assertIsNone(lp.window_metrics(win(100, 79.9, 10), 0.0, "PACE_TO_RESET", NOW)["alert"])
        self.assertEqual(lp.window_metrics(win(100, 80, 10), 0.0, "PACE_TO_RESET", NOW)["alert"], "warning")
        self.assertEqual(lp.window_metrics(win(100, 99.9, 10), 0.0, "PACE_TO_RESET", NOW)["alert"], "warning")
        self.assertEqual(lp.window_metrics(win(100, 100, 10), 0.0, "PACE_TO_RESET", NOW)["alert"], "exhausted")
        self.assertEqual(lp.window_metrics(win(100, 120, 10), 0.0, "PACE_TO_RESET", NOW)["alert"], "exhausted")

    def test_exhausted_is_a_state_not_a_pace_alarm(self):
        m = lp.window_metrics(win(100, 100, 10), 0.0, "PACE_TO_RESET", NOW)  # no burn rate given
        self.assertTrue(m["exhausted"])
        self.assertEqual(m["alert"], "exhausted")
        self.assertFalse(m["reset_passed"])

    def test_reset_passed_is_a_distinct_state(self):
        m = lp.window_metrics(win(100, 10, -1, rate=5), 0.0, "PACE_TO_RESET", NOW)
        self.assertTrue(m["reset_passed"])
        self.assertFalse(m["exhausted"])
        self.assertIsNone(m["alert"])

    def test_consumption_does_not_depend_on_pace(self):
        # No burn rate: used/remaining/alert come straight from used vs limit.
        m = lp.window_metrics(win(100, 85, 10), 0.0, "PACE_TO_RESET", NOW)
        self.assertIsNone(m["pi"])
        self.assertEqual(m["used_pct"], 0.85)
        self.assertEqual(m["remaining_pct"], 0.15)
        self.assertEqual(m["alert"], "warning")

    def test_subscription_alert_aggregates_windows(self):
        s = lp.subscription_metrics(sub([win(100, 85, 2, rate=1, wid="a"),
                                         win(100, 40, 50, rate=1, wid="b")]), NOW)
        self.assertEqual(s["alert"], "warning")
        self.assertFalse(s["exhausted"])
        s = lp.subscription_metrics(sub([win(100, 100, 2, rate=1, wid="a"),
                                         win(100, 40, 50, rate=1, wid="b")]), NOW)
        self.assertEqual(s["alert"], "exhausted")
        self.assertTrue(s["exhausted"])
        s = lp.subscription_metrics(sub([win(100, 40, 2, rate=1, wid="a")]), NOW)
        self.assertIsNone(s["alert"])
        self.assertFalse(s["exhausted"])


class Contract(unittest.TestCase):
    def test_bad_entries_are_skipped_with_a_reason(self):
        doc = {"schema_version": "1.0", "subscriptions": [
            {"id": "ok", "policy": "BURN_FAST", "windows": [win(10, 1, 1, rate=1)]},
            {"id": "nopolicy", "windows": [win(10, 1, 1)]},
            {"id": "nowindows", "policy": "PACE_TO_RESET", "windows": []},
            {"id": "badwin", "policy": "PACE_TO_RESET", "windows": [{"limit": "x", "used": 1, "reset_at": "?"}]},
            "not a dict"]}
        subs, errors = lp.validate(doc)
        self.assertEqual([s["id"] for s in subs], ["ok"])
        self.assertEqual(len(errors), 4)

    def test_wrong_version_is_reported_not_fatal(self):
        subs, errors = lp.validate({"schema_version": "9", "subscriptions": []})
        self.assertEqual(subs, [])
        self.assertTrue(any("schema_version" in e for e in errors))


class Resilience(unittest.TestCase):
    def test_keeps_the_last_valid_state(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "subs.json"
            good = {"schema_version": "1.0", "updated_at": iso(NOW),
                    "subscriptions": [{"id": "a", "policy": "BURN_FAST", "windows": [win(10, 1, 1, rate=1)]}]}
            path.write_text(json.dumps(good))
            src = lp.TelemetrySource(path)
            first = src.read(NOW)
            self.assertFalse(first["stale"])
            self.assertEqual(len(first["subscriptions"]), 1)
            path.write_text("{ broken json")
            os.utime(path, (NOW.timestamp() + 5, NOW.timestamp() + 5))
            second = src.read(NOW)
            self.assertTrue(second["stale"])
            self.assertIn("could not read", second["stale_reason"])
            self.assertEqual([s["id"] for s in second["subscriptions"]], ["a"])
            path.unlink()
            third = src.read(NOW)
            self.assertTrue(third["stale"])
            self.assertEqual(len(third["subscriptions"]), 1)

    def test_old_telemetry_is_flagged(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "subs.json"
            path.write_text(json.dumps({"schema_version": "1.0", "updated_at": iso(NOW - timedelta(hours=2)),
                                        "subscriptions": []}))
            out = lp.TelemetrySource(path).read(NOW)
            self.assertTrue(out["stale"])
            self.assertIn("old", out["stale_reason"])

    def test_missing_file_from_the_start(self):
        out = lp.TelemetrySource(Path("/nonexistent/subs.json")).read(NOW)
        self.assertEqual(out["subscriptions"], [])
        self.assertTrue(out["stale"])


class NoExampleFallback(unittest.TestCase):
    """With no owner file the cockpit reports no reading, never fake example accounts."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.owner = Path(self.tmp.name) / "subs.json"
        os.environ["ORACFIT_SUBSCRIPTIONS"] = str(self.owner)
        os.environ["ORACFIT_SECRETS_FILE"] = str(Path(self.tmp.name) / "secrets.env")
        os.environ["ORACFIT_PROVIDERS_FILE"] = str(Path(self.tmp.name) / "providers.json")
        os.environ["CODEX_HOME"] = str(Path(self.tmp.name) / "codex")
        ps._sources.clear()
        ps._codex_cache.clear()
        ps._copilot_cache.clear()
        ps._copilot_good = None
        self._real_run = patch_gh_fail()

    def tearDown(self):
        for key in ("ORACFIT_SUBSCRIPTIONS", "ORACFIT_SECRETS_FILE", "ORACFIT_PROVIDERS_FILE", "CODEX_HOME"):
            os.environ.pop(key, None)
        subprocess.run = self._real_run
        ps._copilot_good = None
        self.tmp.cleanup()

    def test_missing_owner_file_shows_no_reading(self):
        d = ps.build(None, now=NOW)
        self.assertEqual(d["subscriptions"], [])
        src = d["sources"][0]
        self.assertEqual(src["name"], "file")
        self.assertTrue(src["stale"])
        self.assertIsNone(src.get("example"))
        blob = json.dumps(d)
        self.assertNotIn("claude-pro-main", blob)
        self.assertNotIn('"example"', blob)

    def test_owner_file_is_still_the_real_source(self):
        self.owner.write_text(json.dumps({"schema_version": "1.0", "updated_at": iso(NOW),
                                          "subscriptions": [{"id": "mine", "label": "Mine",
                                                             "policy": "BURN_FAST",
                                                             "windows": [win(10, 9, 1, rate=1)]}]}))
        d = ps.build(None, now=NOW)
        self.assertEqual([s["id"] for s in d["subscriptions"]], ["mine"])
        self.assertNotIn('"example"', json.dumps(d))


class AntigravitySource(unittest.TestCase):
    """Real quota: the queue's _cota.json, burn rate measured from its git history."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        for args in (["init", "-q"], ["config", "user.email", "t@x"], ["config", "user.name", "t"]):
            subprocess.run(["git", "-C", str(self.repo), *args], check=True)
        (self.repo / "tarefas-beelink").mkdir()  # english-ok: queue directory
        (self.repo / "respostas-beelink").mkdir()  # english-ok: queue directory
        os.environ["CODEX_HOME"] = str(Path(self.tmp.name) / "codex")
        ps._copilot_cache.clear()
        ps._copilot_good = None
        self._real_run = patch_gh_fail()

    def tearDown(self):
        os.environ.pop("CODEX_HOME", None)
        subprocess.run = self._real_run
        self.tmp.cleanup()

    def write_quota(self, t: datetime, left_5h, left_week, reset_5h, reset_week):
        # english-ok-begin: the queue's _cota.json keys
        doc = {"cinco_horas_pct": left_5h, "semanal_pct": left_week, "restante_pct": min(left_5h, left_week),
               "renova_5h": iso(reset_5h), "renova_semanal": iso(reset_week), "atualizado_em": iso(t)}
        # english-ok-end
        (self.repo / "respostas-beelink" / "_cota.json").write_text(json.dumps(doc))  # english-ok: queue dir
        env = {**os.environ, "GIT_COMMITTER_DATE": iso(t), "GIT_AUTHOR_DATE": iso(t)}
        subprocess.run(["git", "-C", str(self.repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "q"], check=True, env=env)

    def test_rates_from_history(self):
        r5, rw = NOW + timedelta(hours=3), NOW + timedelta(days=4)
        self.write_quota(NOW - timedelta(hours=20), 100, 95, NOW - timedelta(hours=17), rw)  # older 5h cycle
        self.write_quota(NOW - timedelta(hours=1), 90, 90, r5, rw)
        self.write_quota(NOW, 80, 88, r5, rw)
        d = ps.build(self.repo, now=NOW)
        ag = [s for s in d["subscriptions"] if s["id"] == "antigravity-beelink"][0]
        short, weekly = ag["windows"]
        self.assertEqual(short["v_now"], 10.0)   # 10 % used in the last hour
        self.assertEqual(weekly["v_now"], 0.35)  # 7 % over 20 h (same weekly cycle)
        self.assertEqual(short["used"], 20)
        self.assertFalse(ag["stale"])
        self.assertEqual(ag["source"], "agy-ponte (beelink)")

    def test_old_reading_is_stale_and_no_history_means_unknown(self):
        self.write_quota(NOW - timedelta(hours=1), 50, 50, NOW + timedelta(hours=2), NOW + timedelta(days=2))
        d = ps.build(self.repo, now=NOW)
        ag = [s for s in d["subscriptions"] if s["id"] == "antigravity-beelink"][0]
        self.assertTrue(ag["stale"])
        self.assertIn("60 min", ag["stale_reason"])
        self.assertEqual(ag["zone"], "unknown")

    def test_percent_left_becomes_used_and_remaining_is_the_complement(self):
        self.write_quota(NOW, 75, 90, NOW + timedelta(hours=3), NOW + timedelta(days=4))
        d = ps.build(self.repo, now=NOW)
        ag = [s for s in d["subscriptions"] if s["id"] == "antigravity-beelink"][0]
        used = {w["window_id"]: w["used"] for w in ag["windows"]}
        self.assertEqual(used["short_5h"], 25.0)   # 75 % left -> 25 % used
        self.assertEqual(used["weekly"], 10.0)     # 90 % left -> 10 % used
        short = [w for w in ag["windows"] if w["window_id"] == "short_5h"][0]
        self.assertEqual(short["used_pct"], 0.25)
        self.assertEqual(short["remaining_pct"], 0.75)

    def test_no_quota_file_means_no_card(self):
        d = ps.build(self.repo, now=NOW)
        self.assertNotIn("antigravity-beelink", [s["id"] for s in d["subscriptions"]])

    def test_broken_quota_file_means_no_card(self):
        (self.repo / "respostas-beelink" / "_cota.json").write_text("{ not json")  # english-ok: queue dir
        d = ps.build(self.repo, now=NOW)
        self.assertNotIn("antigravity-beelink", [s["id"] for s in d["subscriptions"]])


class CodexSource(unittest.TestCase):
    """Rate limits read from the Codex CLI's own session files."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        os.environ["CODEX_HOME"] = str(self.home)
        ps._codex_cache.clear()

    def tearDown(self):
        os.environ.pop("CODEX_HOME", None)
        self.tmp.cleanup()

    def _write(self, lines):
        d = self.home / "sessions" / "2026" / "12" / "21"
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "rollout-test.jsonl", "w", encoding="utf-8") as fh:
            fh.write('{"timestamp": "2026-12-21T10:00:00Z", "type": "session_meta", "payload": {}}\n')
            for t, p_used, s_used, limit_id in lines:
                rl = {"limit_id": limit_id,
                      "primary": {"used_percent": p_used, "window_minutes": 300, "resets_at": 1766340000},
                      "secondary": {"used_percent": s_used, "window_minutes": 10080, "resets_at": 1766700000}}
                fh.write(json.dumps({"timestamp": t, "type": "event_msg",
                                     "payload": {"type": "token_count", "info": None, "rate_limits": rl}}) + "\n")

    def test_no_sessions_means_no_card(self):
        self.assertEqual(ps.codex_subscriptions({}, datetime(2026, 12, 21, 12, tzinfo=timezone.utc)), [])

    def test_windows_and_rates(self):
        self._write([("2026-12-21T11:00:00Z", 10.0, 5.0, "codex"),
                     ("2026-12-21T11:30:00Z", 90.0, 50.0, "gpt-other"),  # another limit: ignored
                     ("2026-12-21T12:00:00Z", 20.0, 6.0, "codex")])
        now = datetime(2026, 12, 21, 12, 5, tzinfo=timezone.utc)
        subs = ps.codex_subscriptions({}, now)
        self.assertEqual(len(subs), 1)
        w = {x["window_id"]: x for x in subs[0]["windows"]}
        self.assertEqual(w["short_5h"]["used"], 20.0)
        self.assertAlmostEqual(w["short_5h"]["burn_rate_1h"], 10.0, places=3)
        self.assertAlmostEqual(w["weekly"]["burn_rate_24h"], 24.0, places=3)
        self.assertEqual(w["short_5h"]["reset_at"],
                         datetime.fromtimestamp(1766340000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        self.assertTrue(w["weekly"]["rate_estimated"])
        self.assertNotIn("codex", [p["id"] for p in ps.unmetered_providers(["codex"])])

    def test_broken_session_lines_are_skipped(self):
        d = self.home / "sessions" / "2026" / "12" / "21"
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "rollout-test.jsonl", "w", encoding="utf-8") as fh:
            fh.write('{"timestamp": "2026-12-21T10:00:00Z", "type": "session_meta", "payload": {}}\n')
            fh.write('{"timestamp": "2026-12-21T11:00:00Z", "payload": {"rate_limits": \n')  # broken
            fh.write(json.dumps({"timestamp": "2026-12-21T12:00:00Z", "type": "event_msg",
                                 "payload": {"type": "token_count", "info": None, "rate_limits": {
                                     "limit_id": "codex",
                                     "primary": {"used_percent": 20.0, "window_minutes": 300,
                                                 "resets_at": 1766340000},
                                     "secondary": {"used_percent": 6.0, "window_minutes": 10080,
                                                   "resets_at": 1766700000}}}}) + "\n")
        subs = ps.codex_subscriptions({}, datetime(2026, 12, 21, 12, 5, tzinfo=timezone.utc))
        self.assertEqual(len(subs), 1)
        self.assertEqual(subs[0]["windows"][0]["used"], 20.0)

    def test_old_reading_is_stale(self):
        self._write([("2026-12-21T11:00:00Z", 20.0, 6.0, "codex")])  # 7 h before NOW
        os.environ["ORACFIT_SUBSCRIPTIONS"] = str(self.home / "subs.json")
        os.environ["ORACFIT_SECRETS_FILE"] = str(self.home / "secrets.env")
        ps._sources.clear()
        ps._copilot_cache.clear()
        ps._copilot_good = None
        self._real_run = patch_gh_fail()
        try:
            d = ps.build(None, now=NOW)
        finally:
            subprocess.run = self._real_run
            ps._copilot_good = None
            os.environ.pop("ORACFIT_SUBSCRIPTIONS", None)
            os.environ.pop("ORACFIT_SECRETS_FILE", None)
        codex = [s for s in d["subscriptions"] if s["id"] == "codex"][0]
        self.assertTrue(codex["stale"])
        self.assertIsNotNone(codex["stale_reason"])


class DeepSeekBalance(unittest.TestCase):
    """The prepaid balance card reads DeepSeek's /user/balance with the panel's key."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.secrets = Path(self.tmp.name) / "secrets.env"
        os.environ["ORACFIT_SECRETS_FILE"] = str(self.secrets)
        ps._balance_cache.clear()

    def tearDown(self):
        os.environ.pop("ORACFIT_SECRETS_FILE", None)
        self.tmp.cleanup()

    def test_no_key_no_card(self):
        self.assertEqual(ps.balances(NOW), [])

    def test_balance_read_and_key_sent_only_as_header(self):
        import io
        import urllib.request
        self.secrets.write_text("DEEPSEEK_API_KEY=sk-test-123456789012\n", encoding="utf-8")
        seen = {}

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake(req, timeout=0):
            seen["url"] = req.full_url
            seen["auth"] = req.get_header("Authorization")
            return Resp(json.dumps({"is_available": True, "balance_infos": [
                {"currency": "USD", "total_balance": "10.00", "granted_balance": "0.00",
                 "topped_up_balance": "10.00"}]}).encode())

        orig = urllib.request.urlopen
        urllib.request.urlopen = fake
        try:
            b = ps.balances(NOW)[0]
        finally:
            urllib.request.urlopen = orig
        self.assertEqual(seen["url"], "https://api.deepseek.com/user/balance")
        self.assertEqual(seen["auth"], "Bearer sk-test-123456789012")
        self.assertEqual((b["ok"], b["total"], b["currency"], b["available"]), (True, "10.00", "USD", True))
        self.assertNotIn("sk-test", json.dumps(b))
        self.assertNotIn("deepseek", [p["id"] for p in ps.unmetered_providers([], ("deepseek",))])


class GlmQuota(unittest.TestCase):
    """Z.ai Coding Plan limits become gauges; the rate comes from local samples."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["ORACFIT_SECRETS_FILE"] = str(Path(self.tmp.name) / "secrets.env")
        os.environ["XDG_CACHE_HOME"] = str(Path(self.tmp.name) / "cache")
        Path(os.environ["ORACFIT_SECRETS_FILE"]).write_text("ZAI_API_KEY=zai-test-123456789\n", encoding="utf-8")
        ps._quota_cache.clear()

    def tearDown(self):
        os.environ.pop("ORACFIT_SECRETS_FILE", None)
        os.environ.pop("XDG_CACHE_HOME", None)
        self.tmp.cleanup()

    def _read(self, now, short_pct, weekly_pct):
        import io
        import urllib.request
        reset5 = int((NOW + timedelta(hours=3)).timestamp() * 1000)
        resetw = int((NOW + timedelta(days=5)).timestamp() * 1000)
        body = {"code": 200, "data": {"limits": [
            {"type": "TOKENS_LIMIT", "unit": 3, "number": 5, "percentage": short_pct, "nextResetTime": reset5},
            {"type": "TOKENS_LIMIT", "unit": 6, "number": 1, "percentage": weekly_pct, "nextResetTime": resetw},
            {"type": "TIME_LIMIT", "unit": 5, "number": 1, "percentage": 1, "nextResetTime": resetw}]}}
        seen = {}

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake(req, timeout=0):
            seen["auth"] = req.get_header("Authorization")
            return Resp(json.dumps(body).encode())

        orig = urllib.request.urlopen
        urllib.request.urlopen = fake
        ps._quota_cache.clear()
        try:
            return ps.glm_subscriptions(now), seen
        finally:
            urllib.request.urlopen = orig

    def test_windows_and_sampled_rate(self):
        subs, seen = self._read(NOW, 3, 19)
        self.assertEqual(seen["auth"], "zai-test-123456789")
        w = {x["window_id"]: x for x in subs[0]["windows"]}
        self.assertEqual(sorted(w), ["short_5h", "weekly"])
        self.assertEqual(w["short_5h"]["label"], "Janela 5h")
        self.assertNotIn("burn_rate_1h", w["short_5h"])
        subs, _ = self._read(NOW + timedelta(minutes=30), 13, 20)
        w = {x["window_id"]: x for x in subs[0]["windows"]}
        self.assertAlmostEqual(w["short_5h"]["burn_rate_1h"], 20.0, places=3)
        self.assertAlmostEqual(w["weekly"]["burn_rate_24h"], 48.0, places=3)
        self.assertNotIn("zai-test", ps.samples_path().read_text(encoding="utf-8"))

    def test_no_key_means_no_card(self):
        Path(os.environ["ORACFIT_SECRETS_FILE"]).write_text("", encoding="utf-8")
        self.assertEqual(ps.glm_subscriptions(NOW), [])

    def test_api_error_means_no_card(self):
        import urllib.error
        import urllib.request

        def fail(req, timeout=0):
            raise urllib.error.URLError("boom")

        orig = urllib.request.urlopen
        urllib.request.urlopen = fail
        try:
            self.assertEqual(ps.glm_subscriptions(NOW), [])
        finally:
            urllib.request.urlopen = orig


class CopilotSource(unittest.TestCase):
    """GitHub Copilot quota read via `gh api copilot_internal/user` (argv, no shell)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.real_run = subprocess.run
        ps._copilot_cache.clear()
        ps._copilot_good = None

    def tearDown(self):
        subprocess.run = self.real_run
        ps._copilot_cache.clear()
        ps._copilot_good = None
        self.tmp.cleanup()

    def _gh(self, body=None, returncode=0):
        seen = {}

        def fake(argv, *a, **k):
            seen["argv"] = list(argv)
            seen["shell"] = k.get("shell")
            return subprocess.CompletedProcess(argv, returncode, body or "", "")

        subprocess.run = fake
        return seen

    @staticmethod
    def _body(percent_remaining=71.5, unlimited=False):
        return json.dumps({"login": "secret-login", "quota_reset_date": "2027-01-01",
                           "quota_reset_date_utc": "2027-01-01T00:00:00.000Z",
                           "quota_snapshots": {"premium_interactions": {
                               "percent_remaining": percent_remaining, "remaining": 143,
                               "entitlement": 200, "unlimited": unlimited}}})

    def test_argv_without_shell(self):
        seen = self._gh(returncode=1)
        self.assertEqual(ps.copilot_subscriptions(NOW), [])
        self.assertEqual(seen["argv"], ["gh", "api", "copilot_internal/user"])
        self.assertFalse(seen["shell"])

    def test_remaining_becomes_used(self):
        self._gh(self._body(percent_remaining=71.5))
        subs = ps.copilot_subscriptions(NOW)
        self.assertEqual(len(subs), 1)
        s = subs[0]
        self.assertEqual((s["id"], s["label"], s["provider"]), ("copilot", "GitHub Copilot", "github"))
        self.assertEqual(s["source"], "gh-copilot")
        self.assertFalse(s["stale"])
        self.assertIsNone(s["stale_reason"])
        w = s["windows"][0]
        self.assertEqual(w["used"], 28.5)
        self.assertEqual(w["limit"], 100)
        self.assertEqual(w["reset_at"], "2027-01-01T00:00:00Z")

    def test_no_raw_stdout_or_login_leaks(self):
        self._gh(self._body())
        blob = json.dumps(ps.copilot_subscriptions(NOW))
        self.assertNotIn("secret-login", blob)
        self.assertNotIn("quota_snapshots", blob)
        self.assertNotIn("endpoints", blob)

    def test_error_means_no_card(self):
        self._gh(returncode=1)
        self.assertEqual(ps.copilot_subscriptions(NOW), [])

    def test_bad_json_means_no_card(self):
        self._gh("not json")
        self.assertEqual(ps.copilot_subscriptions(NOW), [])

    def test_missing_field_means_no_card(self):
        self._gh('{"quota_reset_date": "2027-01-01", "quota_snapshots": {}}')
        self.assertEqual(ps.copilot_subscriptions(NOW), [])

    def test_unlimited_premium_has_no_meter(self):
        self._gh(self._body(unlimited=True))
        self.assertEqual(ps.copilot_subscriptions(NOW), [])

    def test_entitlement_fallback_used(self):
        body = json.dumps({"quota_reset_date": "2027-01-01",
                           "quota_snapshots": {"premium_interactions": {
                               "remaining": 150, "entitlement": 200}}})
        self._gh(body)
        self.assertEqual(ps.copilot_subscriptions(NOW)[0]["windows"][0]["used"], 25.0)

    def test_date_only_reset_is_parsed(self):
        body = json.dumps({"quota_reset_date": "2027-01-01",
                           "quota_snapshots": {"premium_interactions": {"percent_remaining": 50.0}}})
        self._gh(body)
        self.assertEqual(ps.copilot_subscriptions(NOW)[0]["windows"][0]["reset_at"],
                         "2027-01-01T00:00:00Z")

    def test_keeps_last_good_reading_as_stale(self):
        self._gh(self._body(percent_remaining=71.5))
        first = ps.copilot_subscriptions(NOW)
        self.assertEqual(first[0]["windows"][0]["used"], 28.5)
        ps._copilot_cache.clear()  # force a fresh fetch on the next call
        self._gh(returncode=1)
        second = ps.copilot_subscriptions(NOW)
        self.assertEqual(len(second), 1)
        self.assertTrue(second[0]["stale"])
        self.assertIsNotNone(second[0]["stale_reason"])
        self.assertEqual(second[0]["windows"][0]["used"], 28.5)


class UnmeteredPlans(unittest.TestCase):
    """OpenCode Go and Cursor are no-meter plans, never a zero quota; providers with their own
    reading never show up as no-meter just because that reading is missing."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        os.environ["ORACFIT_SUBSCRIPTIONS"] = str(root / "subs.json")
        os.environ["ORACFIT_SECRETS_FILE"] = str(root / "secrets.env")
        os.environ["CODEX_HOME"] = str(root / "codex")
        ps._sources.clear()
        ps._codex_cache.clear()
        ps._copilot_cache.clear()
        ps._copilot_good = None
        ps._balance_cache.clear()
        ps._quota_cache.clear()
        self._real_run = patch_gh_fail()

    def tearDown(self):
        for key in ("ORACFIT_SUBSCRIPTIONS", "ORACFIT_SECRETS_FILE", "CODEX_HOME"):
            os.environ.pop(key, None)
        subprocess.run = self._real_run
        ps._copilot_good = None
        self.tmp.cleanup()

    def test_no_meter_plans_never_become_zero_quota(self):
        d = ps.build(None, now=NOW)
        self.assertEqual([s["id"] for s in d["subscriptions"]], [])
        self.assertEqual(d["balances"], [])
        unmetered = {p["id"]: p for p in d["unmetered"]}
        # The two plans the cockpit must keep as "no meter":
        self.assertIn("cursor", unmetered)
        self.assertIn("opencode-go", unmetered)
        # Providers that carry their own reading are never "no meter", even without one:
        for metered in ("deepseek", "glm", "antigravity", "codex"):
            self.assertNotIn(metered, unmetered)
        # "no meter" is a description, never a numeric (zero) quota:
        for p in d["unmetered"]:
            self.assertIsInstance(p.get("quota", ""), str)


class GpuSource(unittest.TestCase):
    """RTX 3090 probed over SSH by argv: stopped is a state, never a failed probe."""

    BUSY_SMI = """\
Mon Dec 21 18:00:00 2026
+-----------------------------------------------------------------------------+
| NVIDIA-SMI 525.60.11    Driver Version: 525.60.11    CUDA Version: 12.0     |
|-------------------------------+----------------------+----------------------+
| GPU  Name        Persistence-M| Bus-Id        Disp.A | Volatile Uncorr. ECC |
| Fan  Temp  Perf  Pwr:Usage/Cap|         Memory-Usage | GPU-Util  Compute M. |
|===============================+======================+======================|
|   0  NVIDIA GeForce RTX 3090     Off  | 00000000:01:00.0 Off |                  N/A |
| 30%   45C    P2    90W / 350W |   9216MiB / 24576MiB |     45%      Default |
+-------------------------------+----------------------+----------------------+
| Processes:                                                                  |
|  GPU   GI   CI        PID   Type   Process name                  GPU Memory |
|=============================================================================|
|    0   N/A  N/A      1234      C   python                            8192MiB |
+-----------------------------------------------------------------------------+
"""

    IDLE_SMI = """\
Mon Dec 21 18:00:00 2026
+-----------------------------------------------------------------------------+
| NVIDIA-SMI 525.60.11    Driver Version: 525.60.11    CUDA Version: 12.0     |
|-------------------------------+----------------------+----------------------+
| GPU  Name        Persistence-M| Bus-Id        Disp.A | Volatile Uncorr. ECC |
| Fan  Temp  Perf  Pwr:Usage/Cap|         Memory-Usage | GPU-Util  Compute M. |
|===============================+======================+======================|
|   0  NVIDIA GeForce RTX 3090     Off  | 00000000:01:00.0 Off |                  N/A |
| 30%   35C    P8    20W / 350W |      0MiB / 24576MiB |      0%      Default |
+-------------------------------+----------------------+----------------------+
| Processes:                                                                  |
|  GPU   GI   CI        PID   Type   Process name                  GPU Memory |
|=============================================================================|
|  No running processes found                                                 |
+-----------------------------------------------------------------------------+
"""

    def setUp(self):
        self.real_run = subprocess.run
        ps._gpu_cache.clear()
        ps._gpu_good = None

    def tearDown(self):
        subprocess.run = self.real_run
        ps._gpu_cache.clear()
        ps._gpu_good = None

    def _ssh(self, stdout=None, returncode=0, exc=None):
        seen = {}

        def fake(argv, *a, **k):
            seen["argv"] = list(argv)
            seen["shell"] = k.get("shell")
            seen["timeout"] = k.get("timeout")
            if exc is not None:
                raise exc
            return subprocess.CompletedProcess(argv, returncode, stdout or "", "")

        subprocess.run = fake
        return seen

    def test_argv_without_shell_and_with_timeout(self):
        seen = self._ssh(stdout=self.IDLE_SMI)
        ps.gpu_reading(NOW)
        self.assertEqual(seen["argv"],
                         ["ssh", "-F", os.path.expanduser("~/.ssh/config.d/noel-gpu"),
                          "noel-gpu", "nvidia-smi"])
        self.assertFalse(seen["shell"])
        self.assertEqual(seen["timeout"], ps.GPU_SSH_TIMEOUT_S)

    def test_busy_gpu(self):
        self._ssh(stdout=self.BUSY_SMI)
        r = ps.gpu_reading(NOW)
        self.assertTrue(r["ok"])
        self.assertTrue(r["available"])
        self.assertEqual(r["gpu"], "NVIDIA GeForce RTX 3090")
        self.assertEqual(r["utilization_pct"], 45.0)
        self.assertEqual(r["memory_used_mib"], 9216)
        self.assertEqual(r["memory_total_mib"], 24576)
        self.assertEqual(r["processes"], 1)
        self.assertTrue(r["busy"])
        self.assertFalse(r["stale"])
        self.assertIsNone(r["error"])
        self.assertEqual(r["checked_at"], iso(NOW))

    def test_stopped_gpu_is_a_state_not_a_failure(self):
        self._ssh(stdout=self.IDLE_SMI)
        r = ps.gpu_reading(NOW)
        self.assertTrue(r["ok"])
        self.assertTrue(r["available"])
        self.assertEqual(r["utilization_pct"], 0.0)
        self.assertEqual(r["processes"], 0)
        self.assertFalse(r["busy"])      # stopped, not failed
        self.assertFalse(r["stale"])
        self.assertIsNone(r["error"])

    def test_ssh_failure_is_no_reading_not_stopped(self):
        self._ssh(returncode=255)
        r = ps.gpu_reading(NOW)
        self.assertFalse(r["ok"])
        self.assertFalse(r["available"])
        self.assertIsNone(r["busy"])     # never looks like "stopped"
        self.assertIsNotNone(r["error"])
        self.assertTrue(r["stale"])
        self.assertIsNone(r["gpu"])

    def test_ssh_timeout_is_no_reading(self):
        self._ssh(exc=subprocess.TimeoutExpired(["ssh"], 10))
        r = ps.gpu_reading(NOW)
        self.assertFalse(r["ok"])
        self.assertIn("timed out", r["error"])

    def test_missing_ssh_binary_is_no_reading(self):
        self._ssh(exc=FileNotFoundError("ssh"))
        r = ps.gpu_reading(NOW)
        self.assertFalse(r["ok"])
        self.assertIn("ssh", r["error"])

    def test_unparseable_output_is_no_reading(self):
        self._ssh(stdout="something that is not nvidia-smi")
        r = ps.gpu_reading(NOW)
        self.assertFalse(r["ok"])
        self.assertIsNotNone(r["error"])

    def test_no_raw_output_or_process_name_leaks(self):
        self._ssh(stdout=self.BUSY_SMI)
        blob = json.dumps(ps.gpu_reading(NOW))
        for secret in ("NVIDIA-SMI", "Driver Version", "CUDA Version", "python", "1234",
                       "9216MiB", "8192MiB", "00000000:01:00.0", "45C"):
            self.assertNotIn(secret, blob)

    def test_keeps_last_good_reading_as_stale(self):
        self._ssh(stdout=self.BUSY_SMI)
        first = ps.gpu_reading(NOW)
        self.assertTrue(first["busy"])
        self.assertEqual(first["utilization_pct"], 45.0)
        ps._gpu_cache.clear()  # force a fresh probe on the next call
        self._ssh(returncode=255)
        second = ps.gpu_reading(NOW)
        self.assertTrue(second["ok"])
        self.assertTrue(second["stale"])
        self.assertIsNotNone(second["stale_reason"])
        self.assertTrue(second["busy"])
        self.assertEqual(second["utilization_pct"], 45.0)
        self.assertEqual(second["checked_at"], iso(NOW))


class ActivitySource(unittest.TestCase):
    """What each executor does and for how long, from the store, dispatch events and the queue.

    A runner that died without closing its run must show as "unknown", never as "running"."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.logs = Path(self.tmp.name) / "logs"
        self.logs.mkdir(parents=True)
        self.queue = Path(self.tmp.name) / "queue"
        cc._gpu = cc.GpuActivity()

    def tearDown(self):
        cc._gpu = cc.GpuActivity()
        self.tmp.cleanup()

    def _store_line(self, rec):
        with (self.logs / "delegations.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")

    def _event_line(self, rec):
        with (self.logs / "events.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")

    def test_store_running_delegation_has_real_duration(self):
        start = NOW - timedelta(minutes=90)
        self._store_line({"v": 1, "ts": iso(start), "op": "create", "id": "d-1",
                          "title": "Write the report", "agent": "claude", "model": "opus",
                          "source": "mcp"})
        self._store_line({"v": 1, "ts": iso(start), "op": "state", "id": "d-1", "state": "running"})
        self._store_line({"v": 1, "ts": iso(NOW - timedelta(minutes=5)), "op": "step", "id": "d-1",
                          "text": "read the inputs"})
        self._store_line({"v": 1, "ts": iso(NOW - timedelta(minutes=2)), "op": "step", "id": "d-1",
                          "text": "numbers add up", "kind": "thinking"})
        run = cc.running_entries(self.logs, now=NOW)
        self.assertEqual(len(run), 1)
        e = run[0]
        self.assertEqual((e["executor"], e["state"], e["source"]), ("claude", "running", "store"))
        self.assertEqual(e["started_at"], iso(start))
        self.assertAlmostEqual(e["duration_seconds"], 5400.0, places=1)
        self.assertEqual(e["doing"], "numbers add up")
        self.assertEqual(e["doing_kind"], "thinking")
        self.assertFalse(e["stale"])

    def test_dead_running_delegation_is_unknown_not_alive(self):
        start = NOW - timedelta(hours=20)
        self._store_line({"v": 1, "ts": iso(start), "op": "create", "id": "d-1",
                          "title": "Abandoned task", "agent": "claude", "source": "mcp"})
        self._store_line({"v": 1, "ts": iso(start), "op": "state", "id": "d-1", "state": "running"})
        run = cc.running_entries(self.logs, now=NOW)
        self.assertEqual(len(run), 1)
        e = run[0]
        self.assertEqual(e["state"], "unknown")
        self.assertTrue(e["stale"])
        self.assertIn("h ago", e["stale_reason"])

    def test_dispatch_run_without_finish_is_running(self):
        self._event_line({"v": 1, "ts": iso(NOW - timedelta(minutes=30)), "run_id": "r1",
                          "type": "run_started", "mode": "normal", "task": "task-a",
                          "model_id": "model-x"})
        self._event_line({"v": 1, "ts": iso(NOW - timedelta(minutes=10)), "run_id": "r1",
                          "type": "thinking", "detail": "looking at the spec"})
        run = cc.running_entries(self.logs, now=NOW)
        self.assertEqual(len(run), 1)
        e = run[0]
        self.assertEqual((e["source"], e["executor"], e["state"]), ("dispatch", "model-x", "running"))
        self.assertEqual(e["started_at"], iso(NOW - timedelta(minutes=30)))
        self.assertAlmostEqual(e["duration_seconds"], 1800.0, places=1)
        self.assertEqual(e["doing"], "looking at the spec")
        self.assertEqual(e["doing_kind"], "thinking")

    def test_dispatch_run_finished_is_not_running(self):
        self._event_line({"v": 1, "ts": iso(NOW - timedelta(hours=1)), "run_id": "r1",
                          "type": "run_started", "task": "task-a"})
        self._event_line({"v": 1, "ts": iso(NOW - timedelta(minutes=30)), "run_id": "r1",
                          "type": "run_finished", "status": "pass"})
        self.assertEqual(cc.running_entries(self.logs, now=NOW), [])

    def test_dispatch_run_linked_to_store_is_not_double_counted(self):
        self._store_line({"v": 1, "ts": iso(NOW - timedelta(hours=1)), "op": "create", "id": "d-2",
                          "title": "Linked run", "agent": "opencode", "task": "task-a",
                          "source": "mcp"})
        self._event_line({"v": 1, "ts": iso(NOW - timedelta(minutes=30)), "run_id": "r1",
                          "type": "run_started", "task": "task-a"})
        run = cc.running_entries(self.logs, now=NOW)
        self.assertEqual(len(run), 1)
        self.assertEqual(run[0]["id"], "d-2")
        self.assertEqual(run[0]["source"], "store")
        self.assertEqual(run[0]["started_at"], iso(NOW - timedelta(minutes=30)))

    def test_agy_running_task_from_status_with_duration(self):
        # english-ok-begin: the queue's own directory names and _status.json keys
        (self.queue / "tarefas").mkdir(parents=True)
        (self.queue / "respostas").mkdir(parents=True)
        (self.queue / "tarefas" / "001-x.md").write_text("# Do the thing\n", encoding="utf-8")
        (self.queue / "respostas" / "_status.json").write_text(
            json.dumps({"rodando": [{"nome": "001-x", "inicio": "2026-12-21T16:00:00Z"}]}),
            encoding="utf-8")
        # english-ok-end
        run = cc.running_entries(self.logs, self.queue, NOW)
        self.assertEqual(len(run), 1)
        e = run[0]
        self.assertEqual((e["source"], e["executor"], e["state"]),
                         ("agy-ponte", "antigravity@omarchy", "running"))
        self.assertEqual(e["started_at"], "2026-12-21T16:00:00Z")
        self.assertAlmostEqual(e["duration_seconds"], 7200.0, places=1)

    def test_agy_live_event_is_the_doing(self):
        # english-ok-begin: the queue's own directory names and _status.json keys
        (self.queue / "tarefas").mkdir(parents=True)
        (self.queue / "respostas").mkdir(parents=True)
        (self.queue / "tarefas" / "001-x.md").write_text("# Do the thing\n", encoding="utf-8")
        (self.queue / "respostas" / "_status.json").write_text(
            json.dumps({"rodando": [{"nome": "001-x", "inicio": "2026-12-21T16:00:00Z"}]}),
            encoding="utf-8")
        live = self.queue / "respostas" / "001-x.live.jsonl"
        live.write_text(
            '{"ts": "2026-12-21T17:50:00Z", "type": "tool", "text": "df -h"}\n'
            '{"ts": "2026-12-21T17:59:00Z", "type": "thinking", "text": "disk is 80% full"}\n',
            encoding="utf-8")
        # english-ok-end
        e = cc.running_entries(self.logs, self.queue, NOW)[0]
        self.assertEqual(e["doing"], "disk is 80% full")
        self.assertEqual(e["doing_kind"], "thinking")
        self.assertEqual(e["last_activity_at"], "2026-12-21T17:59:00Z")

    def test_activity_includes_the_gpu(self):
        fake = {"busy": False, "stale": False, "checked_at": iso(NOW),
                "utilization_pct": 0.0, "processes": 0}
        d = cc.activity(self.logs, now=NOW, gpu_reading=lambda now: fake)
        self.assertEqual(d["gpu"]["state"], "idle")
        self.assertEqual(d["gpu"]["since"], iso(NOW))
        self.assertEqual(d["running"], [])


class GpuActivityTracker(unittest.TestCase):
    """Idle time counts only from a valid observation; activity restarts it; gaps are explicit."""

    def _reading(self, busy, now, stale=False):
        return {"busy": busy, "stale": stale, "checked_at": iso(now),
                "utilization_pct": 0.0 if busy is False else 45.0,
                "processes": 0 if busy is False else 1}

    def test_first_idle_observation_starts_the_count(self):
        t = cc.GpuActivity()
        r = t.update(self._reading(False, NOW), NOW)
        self.assertEqual(r["state"], "idle")
        self.assertEqual(r["since"], iso(NOW))
        self.assertEqual(r["duration_seconds"], 0.0)
        self.assertTrue(r["since_lower_bound"])

    def test_idle_count_grows_while_observations_stay_idle(self):
        t = cc.GpuActivity()
        t.update(self._reading(False, NOW), NOW)
        later = NOW + timedelta(minutes=10)
        r = t.update(self._reading(False, later), later)
        self.assertEqual(r["state"], "idle")
        self.assertEqual(r["since"], iso(NOW))
        self.assertAlmostEqual(r["duration_seconds"], 600.0, places=1)

    def test_activity_restarts_the_count(self):
        t = cc.GpuActivity()
        t.update(self._reading(False, NOW), NOW)
        later = NOW + timedelta(hours=1)
        r = t.update(self._reading(True, later), later)
        self.assertEqual(r["state"], "busy")
        self.assertEqual(r["since"], iso(later))
        self.assertEqual(r["duration_seconds"], 0.0)

    def test_transition_back_to_idle_restarts_the_count(self):
        t = cc.GpuActivity()
        t.update(self._reading(False, NOW), NOW)
        t.update(self._reading(True, NOW + timedelta(hours=1)), NOW + timedelta(hours=1))
        later = NOW + timedelta(hours=2)
        r = t.update(self._reading(False, later), later)
        self.assertEqual(r["state"], "idle")
        self.assertEqual(r["since"], iso(later))
        self.assertEqual(r["duration_seconds"], 0.0)

    def test_stale_reading_is_unknown_not_idle(self):
        t = cc.GpuActivity()
        t.update(self._reading(False, NOW), NOW)
        r = t.update(self._reading(False, NOW + timedelta(minutes=5), stale=True),
                     NOW + timedelta(minutes=5))
        self.assertEqual(r["state"], "unknown")
        self.assertIsNone(r["since"])
        self.assertIsNone(r["duration_seconds"])

    def test_unavailable_sensor_is_unknown(self):
        t = cc.GpuActivity()
        r = t.update({"busy": None, "stale": True, "checked_at": iso(NOW)}, NOW)
        self.assertEqual(r["state"], "unknown")
        self.assertIsNone(r["busy"])

    def test_observation_restart_after_a_gap_is_explicit(self):
        t = cc.GpuActivity()
        t.update(self._reading(False, NOW), NOW)
        t.update(self._reading(False, NOW + timedelta(minutes=5), stale=True),
                 NOW + timedelta(minutes=5))
        later = NOW + timedelta(minutes=30)
        r = t.update(self._reading(False, later), later)
        self.assertEqual(r["state"], "idle")
        self.assertEqual(r["since"], iso(later))  # the count restarted after the gap
        self.assertTrue(r["since_lower_bound"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
