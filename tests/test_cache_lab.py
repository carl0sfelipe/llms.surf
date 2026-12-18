#!/usr/bin/env python3
"""Tests of the cache lab. No network: the API is replaced.

Run: python3 tests/test_cache_lab.py
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))

import cache_lab as lab  # noqa: E402

SKILL, FILES = "skill " * 800, "code " * 800
SPECS = [f"spec {n}: " + f"rename {n} " * 60 for n in range(4)]


def predict(order: str, attempts: int = 3) -> dict:
    return lab.run(order, SKILL, FILES, SPECS, attempts, lab.Predictor(), "run 0")


class TheRules(unittest.TestCase):
    """The three rules the provider documents."""

    def test_a_longer_request_hits_the_whole_previous_one(self):
        send, first = lab.Predictor(), [lab.say("user", "a" * 3600)]
        answer, usage = send(first)
        self.assertEqual(usage["hit"], 0)
        _, usage = send([*first, lab.say("assistant", answer), lab.say("user", "more")])
        self.assertGreater(usage["hit"], 1000)

    def test_a_shared_start_is_hit_only_by_the_third(self):
        send, hits = lab.Predictor(), []
        for tail in "bcd":
            hits.append(send([lab.say("user", "a" * 3600 + tail * 360)])[1]["hit"])
        self.assertEqual(hits[:2], [0, 0])
        self.assertGreater(hits[2], 900)

    def test_an_answer_written_again_is_not_the_saved_prefix(self):
        send, first = lab.Predictor(), [lab.say("user", "a" * 3600)]
        answer, _ = send(first)
        exact = send([*first, lab.say("assistant", answer), lab.say("user", "x")])[1]["hit"]
        send = lab.Predictor()
        send(first)
        other = send([*first, lab.say("assistant", answer + " "), lab.say("user", "x")])[1]["hit"]
        self.assertGreaterEqual(exact, other)


class TheOrders(unittest.TestCase):
    def test_every_order_carries_the_same_context(self):
        for order in lab.ORDERS:
            text = lab.flat(lab.ORDERS[order](SKILL, FILES, SPECS[0], 1, []))
            for part in (SKILL, FILES, SPECS[0]):
                self.assertIn(part.strip(), text, order)

    def test_the_better_the_order_the_higher_the_hits(self):
        rate = {order: predict(order)["hit_rate"] for order in lab.ORDERS}
        self.assertGreater(rate["stable-first"], rate["spec-first"])
        self.assertGreater(rate["append-only"], rate["stable-first"])
        self.assertLess(rate["volatile-head"], rate["stable-first"])


class TheCommand(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        (self.folder / "skill.md").write_text(SKILL)
        (self.folder / "spec.md").write_text(SPECS[0])
        self.args = ["--skill", str(self.folder / "skill.md"), "--spec", str(self.folder / "spec.md")]

    def call(self, *more: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = lab.main([*self.args, *more])
        return code, out.getvalue(), err.getvalue()

    def test_a_prediction_sends_nothing_and_says_so(self):
        with mock.patch.object(lab.urllib.request, "urlopen", side_effect=AssertionError("network")):
            code, out, _ = self.call("--json", str(self.folder / "r.json"))
        self.assertEqual(code, 0)
        self.assertIn("PREDICTION", out)
        self.assertFalse(json.loads((self.folder / "r.json").read_text())["live"])

    def test_live_needs_a_key(self):
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}):
            self.assertEqual(self.call("--live")[0], 2)

    def test_the_budget_is_checked_before_the_call(self):
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "k"}), \
                mock.patch.object(lab.urllib.request, "urlopen", side_effect=AssertionError("network")):
            code, out, err = self.call("--live", "--max-usd", "0.00001")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("left out", err)

    def test_live_reports_what_the_api_bills(self):
        reply = {"choices": [{"message": {"content": "ok"}}], "usage": {
            "prompt_cache_hit_tokens": 900, "prompt_cache_miss_tokens": 100, "completion_tokens": 5}}
        response = mock.MagicMock()
        response.__enter__.return_value = io.StringIO()
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "k"}), \
                mock.patch.object(lab.urllib.request, "urlopen", return_value=response), \
                mock.patch.object(lab.json, "load", return_value=reply):
            code, out, _ = self.call("--live", "--pause", "0", "--order", "append-only")
        self.assertEqual(code, 0)
        self.assertIn("MEASURED", out)
        self.assertIn("90%", out)


if __name__ == "__main__":
    unittest.main()
