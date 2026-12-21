#!/usr/bin/env python3
"""Pacing Governor phase 1: contract, resilient reader, PI / ETA / zones (single and mixed reset)."""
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


class AntigravitySource(unittest.TestCase):
    """Real quota: the queue's _cota.json, burn rate measured from its git history."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        for args in (["init", "-q"], ["config", "user.email", "t@x"], ["config", "user.name", "t"]):
            subprocess.run(["git", "-C", str(self.repo), *args], check=True)
        (self.repo / "tarefas-beelink").mkdir()  # english-ok: queue directory
        (self.repo / "respostas-beelink").mkdir()  # english-ok: queue directory

    def tearDown(self):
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


if __name__ == "__main__":
    unittest.main(verbosity=1)
