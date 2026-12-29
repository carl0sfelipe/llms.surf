"""Plan quotas from ai-usagebar, and banked resets: read, planned and spent, against a local server."""

from __future__ import annotations

import http.server
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))
import lib_quota  # noqa: E402

spec = importlib.util.spec_from_file_location("quota_reset", ROOT / "bin" / "quota-reset.py")
quota_reset = importlib.util.module_from_spec(spec)
sys.modules["quota_reset"] = quota_reset
spec.loader.exec_module(quota_reset)

NOW = datetime.now(timezone.utc).replace(microsecond=0)
WEEK, SHORT = 7 * 86400, 5 * 3600


def iso(**delta: float) -> str:
    return (NOW + timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


def entry(name: str, *metrics: tuple, **extra: object) -> dict:
    rows = [{"label": lb, "percent": pc, "reset_at": rs, "window_secs": sec} for lb, pc, rs, sec in metrics]
    return {"id": name, "status": "ready", "stale": False,
            "fetched_at": NOW.strftime("%Y-%m-%dT%H:%M:%S.123456789Z"), "metrics": rows, **extra}


def zai(week: float, short: float = 0, week_reset: str | None = None, **extra: object) -> dict:
    return entry("zai", ("Session (5h)", short, iso(hours=2), SHORT),
                 ("Weekly", week, week_reset or iso(days=5), WEEK),
                 ("MCP tools (monthly)", 100, iso(days=19), 30 * 86400), **extra)


def quota(row: dict) -> lib_quota.Quota | None:
    return lib_quota.quotas({"entries": [row]}, NOW).get(row["id"])


class VerdictTests(unittest.TestCase):
    def test_paid_quota_is_used_almost_to_the_end(self) -> None:
        for percent, action in ((0, "use"), (87, "use"), (96, "use"), (97, "wait"), (100, "exhausted")):
            with self.subTest(percent=percent):
                self.assertEqual(lib_quota.verdict(quota(zai(percent)), NOW)["action"], action)

    def test_the_fullest_window_decides_but_side_gauges_do_not(self) -> None:
        self.assertEqual(lib_quota.verdict(quota(zai(10, short=100)), NOW)["minutes_to_reset"], 120)
        self.assertEqual(lib_quota.verdict(quota(zai(10)), NOW)["action"], "use")  # MCP tools are at 100%

    def test_a_window_past_its_reset_is_empty_again(self) -> None:
        self.assertEqual(lib_quota.verdict(quota(zai(100, week_reset=iso(minutes=-1))), NOW)["action"], "use")

    def test_untrusted_readings_give_no_answer(self) -> None:
        self.assertIsNone(quota({**zai(100), "status": "error"}))
        self.assertIsNone(quota({**zai(100), "stale": True}))
        self.assertIsNone(quota({**zai(100), "fetched_at": iso(hours=-3)}))
        self.assertEqual(lib_quota.quotas(None), {})

    def test_usage_hub_uses_the_plan_quota(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "latest.json"
            env = {**os.environ, "ORACFIT_QUOTA_REPORT": str(report), "ORACFIT_USAGE_OBS": f"{tmp}/none",
                   "ORACFIT_USAGE_DB": f"{tmp}/none.db"}
            banked = {"available": 1, "credits": [{"expires_at": iso(days=4)}]}
            for row, provider, code in ((zai(100, reset_credits=banked), "z.ai", 4), (zai(5), "z.ai", 0),
                                        (entry("anthropic", ("Weekly (7d)", 98, iso(days=1), WEEK)), "claude", 1)):
                report.write_text(json.dumps({"entries": [row]}))
                done = subprocess.run([sys.executable, str(ROOT / "bin/usage-hub.py"), "recommend", "--provider", provider,
                                       "--json"], env=env, capture_output=True, text=True, timeout=20)
                with self.subTest(provider=provider, code=code):
                    self.assertEqual(done.returncode, code, done.stdout + done.stderr)
                    if code == 4:
                        self.assertIn("1 banked reset(s)", done.stdout)


class RuleTests(unittest.TestCase):
    def decide(self, kind: str, expires_h: float, row: dict | None) -> bool:
        reset = quota_reset.Reset("zai", kind, NOW + timedelta(hours=expires_h), {})
        return quota_reset.should_use(reset, quota(row) if row else None, NOW)[0]

    def test_weekly(self) -> None:
        # The case the rule was written for: 99% used, five days to the reset, a reset good for 4d 22h.
        self.assertTrue(self.decide("weekly", 118, zai(99)))
        self.assertFalse(self.decide("weekly", 118, zai(80)))
        self.assertFalse(self.decide("weekly", 118, zai(99, week_reset=iso(hours=20))))
        self.assertTrue(self.decide("weekly", 6, zai(60)))
        self.assertFalse(self.decide("weekly", 6, zai(10)))

    def test_five_hour(self) -> None:
        self.assertTrue(self.decide("5h", 100, zai(40, short=99)))
        self.assertFalse(self.decide("5h", 100, zai(95, short=99)))
        self.assertFalse(self.decide("5h", 100, zai(40, short=30)))
        self.assertFalse(self.decide("5h", 3, zai(40, short=60)))  # hours before it expires there is still time to fill it

    def test_five_hour_last_call(self) -> None:
        minutes = 1 / 60
        self.assertTrue(self.decide("5h", 10 * minutes, zai(40, short=67)))
        self.assertFalse(self.decide("5h", 11 * minutes, zai(40, short=67)))
        self.assertFalse(self.decide("5h", 5 * minutes, zai(40, short=0)))  # nothing to give back
        self.assertFalse(self.decide("5h", 5 * minutes, zai(91, short=67)))
        self.assertFalse(self.decide("5h", 5 * minutes, None))

    def test_no_reading_never_spends(self) -> None:
        self.assertFalse(self.decide("weekly", 1, None))


class Vendor(http.server.BaseHTTPRequestHandler):
    calls: list = []
    mode = "ok"

    def log_message(self, *args: object) -> None:
        pass

    def answer(self, status: int, body: object) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.headers.get("Authorization") != "Bearer SECRET-KEY":
            return self.answer(401, {})
        if self.path.startswith("/api/biz/customer-package-reset/list?targetType=PERSONAL"):
            china = timezone(timedelta(hours=8))
            when = lambda h: (NOW + timedelta(hours=h)).astimezone(china).strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731
            return self.answer(200, {"code": 200, "success": True, "data": {
                "fiveHourResets": [{"recordId": 1, "available": False, "expireTime": when(9)}],
                "weekResets": [{"recordId": 22, "available": True, "expireTime": when(200), "grantType": "GLOBAL"},
                               {"recordId": 21, "available": True, "expireTime": when(118), "grantType": "GLOBAL"},
                               {"recordId": 20, "available": True, "expireTime": when(-1), "grantType": "GLOBAL"}]}})
        if self.path == "/wham/rate-limit-reset-credits":
            return self.answer(200, {"available_count": 1, "credits": [
                {"id": "c1", "status": "available", "expires_at": iso(days=9)},
                {"id": "c0", "status": "redeemed", "expires_at": iso(days=1)}]})
        self.answer(404, {})

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Vendor.calls.append((self.path, body))
        if Vendor.mode == "crash":
            return self.answer(500, {})
        if self.path.startswith("/wham"):
            return self.answer(200, {"code": Vendor.mode if Vendor.mode != "ok" else "reset"})
        self.answer(200, {"code": 200, "success": Vendor.mode == "ok"})


class SpendTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Vendor)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.tmp = Path(tempfile.mkdtemp())
        base = f"http://127.0.0.1:{self.server.server_port}"
        (self.tmp / "auth.json").write_text(json.dumps({"tokens": {"access_token": "SECRET-KEY", "account_id": "a"}}))
        self.report = self.tmp / "latest.json"
        self.report.write_text(json.dumps({"entries": [zai(99)]}))
        self.env = {**os.environ, "ORACFIT_ZAI_BASE": base, "ORACFIT_CODEX_BASE": f"{base}/wham", "ZAI_API_KEY": "SECRET-KEY",
                    "CODEX_HOME": str(self.tmp), "ORACFIT_RESET_STATE": str(self.tmp / "state.jsonl"),
                    "ORACFIT_QUOTA_REPORT": str(self.report), "no_proxy": "127.0.0.1"}
        self.env.pop("ORACFIT_RESET_AUTO", None)
        Vendor.calls, Vendor.mode = [], "ok"

    def run_tool(self, *args: str, **env: str) -> subprocess.CompletedProcess:
        done = subprocess.run([sys.executable, str(ROOT / "bin/quota-reset.py"), *args], env={**self.env, **env},
                              capture_output=True, text=True, timeout=30)
        state = self.tmp / "state.jsonl"
        for text in (done.stdout, done.stderr, state.read_text() if state.exists() else ""):
            self.assertNotIn("SECRET-KEY", text)
        return done

    def test_list_shows_only_what_can_be_spent(self) -> None:
        rows = json.loads(self.run_tool("list", "--json").stdout)["resets"]
        self.assertEqual([(r["provider"], r["kind"]) for r in rows], [("zai", "weekly"), ("zai", "weekly"), ("codex", "weekly")])

    def test_nothing_is_spent_without_the_owner(self) -> None:
        self.assertIn("--yes", self.run_tool("use", "zai").stdout)
        self.assertIn("auto is off", self.run_tool("auto").stdout)
        self.assertTrue(json.loads(self.run_tool("plan", "--json").stdout)["resets"][0]["use"])
        self.assertEqual(Vendor.calls, [])

    def test_use_spends_the_one_that_expires_first(self) -> None:
        self.assertEqual(self.run_tool("use", "zai", "--yes").returncode, 0)
        path, body = Vendor.calls[0]
        request_id = body.pop("requestId")
        self.assertEqual(len(request_id), 36)
        self.assertEqual((path, body), ("/api/biz/customer-package-reset/use",
                         {"targetType": "PERSONAL", "resetType": "WEEK", "recordId": 21, "grantType": "GLOBAL"}))

    def test_an_unknown_outcome_is_retried_with_the_same_id(self) -> None:
        Vendor.mode = "crash"
        self.assertEqual(self.run_tool("use", "zai", "--yes").returncode, 1)
        Vendor.mode = "ok"
        self.assertEqual(self.run_tool("use", "zai", "--yes").returncode, 0)
        self.assertEqual(self.run_tool("use", "zai", "--yes").returncode, 0)
        first, second, third = (body["requestId"] for _, body in Vendor.calls)
        self.assertEqual(first, second)
        self.assertNotEqual(second, third)

    def test_codex(self) -> None:
        self.assertEqual(self.run_tool("use", "codex", "--yes").returncode, 0)
        self.assertEqual(Vendor.calls[0][0], "/wham/rate-limit-reset-credits/consume")
        self.assertEqual(Vendor.calls[0][1]["credit_id"], "c1")
        Vendor.mode = "nothing_to_reset"
        self.assertEqual(self.run_tool("use", "codex", "--yes").returncode, 1)

    def test_auto_follows_the_rule_once_turned_on(self) -> None:
        self.assertIn("zai weekly: reset", self.run_tool("auto", ORACFIT_RESET_AUTO="1").stdout)
        self.assertEqual(len(Vendor.calls), 1)  # Codex has a reset too, but no reading that asks for it
        self.report.write_text(json.dumps({"entries": [zai(3)]}))
        self.run_tool("auto", ORACFIT_RESET_AUTO="1")
        self.assertEqual(len(Vendor.calls), 1)

    def test_no_key_is_an_error_not_a_zero(self) -> None:
        done = self.run_tool("list", ZAI_API_KEY="", CODEX_HOME="/nonexistent")
        self.assertEqual(done.returncode, 1)
        self.assertIn("ZAI_API_KEY is not set", done.stderr)


if __name__ == "__main__":
    unittest.main()
