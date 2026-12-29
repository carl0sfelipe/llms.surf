#!/usr/bin/env python3
"""Tests for bin/fleet-report.py: lane math, unreadable lines, missing lanes, failures."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "bin" / "fleet-report.py"

spec = importlib.util.spec_from_file_location("fleet_report", SCRIPT)
fr = importlib.util.module_from_spec(spec)
sys.modules["fleet_report"] = fr
spec.loader.exec_module(fr)


def tok(output: int) -> dict:
    return {"steps": 3, "input": 10, "output": output, "cached": 0}


def sample_records() -> list[dict]:
    return [
        {"run": "a", "name": "x1", "lane": "kimi", "passed": True, "attempts": 1,
         "seconds": 60, "tokens": tok(1000)},
        {"run": "a", "name": "x2", "lane": "kimi", "passed": True, "attempts": 2,
         "seconds": 100, "tokens": tok(3000)},
        {"run": "a", "name": "x3", "lane": "kimi", "passed": False, "attempts": 3,
         "seconds": 500, "tokens": tok(9000), "why": "boom"},
        {"run": "b", "name": "y1", "lane": "glm", "passed": True, "attempts": 1,
         "seconds": 600, "tokens": tok(40000)},
        {"run": "b", "name": "odd", "passed": False, "why": "KeyError: x"},
    ]


class FleetReportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write_lines(self, name: str, lines: list[str]) -> Path:
        path = self.dir / name
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def write_records(self, name: str, records: list[dict]) -> Path:
        return self.write_lines(name, [json.dumps(r) for r in records])

    def run_cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), *args],
                              capture_output=True, text=True, timeout=20)

    def test_lane_numbers_and_multiple_files(self):
        path = self.write_records("results.jsonl", sample_records())
        report = fr.build_report([path, path])
        self.assertEqual([s["lane"] for s in report["lanes"]], ["kimi", "glm"])

        kimi = report["lanes"][0]
        self.assertEqual(kimi["lane"], "kimi")
        self.assertEqual(kimi["items"], 6)
        self.assertEqual(kimi["passed"], 4)
        self.assertEqual(kimi["first_try"], 2)
        self.assertEqual(kimi["median_seconds"], 100)
        self.assertEqual(kimi["median_output"], 3000)
        self.assertEqual(kimi["output_per_pass"], 6500)  # 2 * (1000 + 3000 + 9000) / 4

        glm = report["lanes"][1]
        self.assertEqual((glm["items"], glm["passed"], glm["first_try"]), (2, 2, 2))
        self.assertEqual((glm["median_seconds"], glm["median_output"]), (600, 40000))
        self.assertEqual(glm["output_per_pass"], 40000)

        # Failed items from both copies are listed, even when they have no lane.
        self.assertEqual(sorted(f["name"] for f in report["failed"]), ["odd", "odd", "x3", "x3"])
        by_name = {f["name"]: f for f in report["failed"]}
        self.assertEqual(by_name["x3"], {"name": "x3", "run": "a", "why": "boom"})

        done = self.run_cli(str(path), str(path), "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), report)

    def test_table_is_compact_and_limits_why_to_80_chars(self):
        records = sample_records()
        long_why = "x" * 120 + "\nsecond line"
        records.append({"run": "r123456789", "name": "a-very-long-item-name", "lane": "q",
                        "passed": False, "attempts": 2, "seconds": 30, "tokens": tok(50),
                        "why": long_why})
        path = self.write_records("table.jsonl", records)
        done = self.run_cli(str(path), str(path))
        self.assertEqual(done.returncode, 0, done.stderr)
        lines = done.stdout.splitlines()
        self.assertTrue(all(len(line) <= 100 for line in lines), lines)
        self.assertTrue(any("kimi" in line for line in lines))
        self.assertTrue(any("glm" in line for line in lines))
        expected_why = " ".join(long_why.split())[:80]
        self.assertTrue(any(expected_why in line for line in lines))
        self.assertFalse(any("x" * 81 in line for line in lines))

    def test_broken_lines_and_non_objects_count_as_unreadable(self):
        good = {"run": "a", "name": "ok", "lane": "glm", "passed": True, "attempts": 1,
                "seconds": 10, "tokens": tok(100)}
        path = self.write_lines("mixed.jsonl", [
            json.dumps(good),
            "{ not json",
            "",
            "   ",
            "[1, 2, 3]",
            "42",
        ])
        report = fr.build_report([path])
        self.assertEqual(report["unreadable"], 3)
        self.assertEqual(report["no_lane"], 0)
        self.assertEqual(report["failed"], [])
        self.assertEqual(len(report["lanes"]), 1)
        self.assertEqual(report["lanes"][0]["items"], 1)

    def test_items_without_lane_are_counted_not_grouped(self):
        records = [
            {"run": "b", "name": "odd", "passed": False, "why": "KeyError: x"},
            {"run": "b", "name": "bare", "lane": None, "passed": False, "why": "no plan left"},
            {"run": "b", "name": "unlabeled", "passed": True},
            {"run": "b", "name": "y1", "lane": "glm", "passed": True, "attempts": 1,
             "seconds": 20, "tokens": tok(200)},
        ]
        path = self.write_records("nolane.jsonl", records)
        report = fr.build_report([path])
        self.assertEqual(report["no_lane"], 3)
        self.assertEqual(report["unreadable"], 0)
        self.assertEqual([s["lane"] for s in report["lanes"]], ["glm"])
        self.assertEqual(report["lanes"][0]["items"], 1)
        self.assertEqual([f["name"] for f in report["failed"]], ["odd", "bare"])
        self.assertEqual(report["failed"][0], {"name": "odd", "run": "b", "why": "KeyError: x"})

    def test_lane_where_nothing_passed_has_null_output_per_pass(self):
        records = [
            {"run": "a", "name": "z1", "lane": "q", "passed": False, "attempts": 1,
             "seconds": 5, "tokens": tok(10)},
            {"run": "a", "name": "z2", "lane": "q", "passed": False, "attempts": 3,
             "seconds": 15, "tokens": tok(30), "why": "oracle said no"},
        ]
        path = self.write_records("zero.jsonl", records)
        report = fr.build_report([path])
        self.assertEqual(len(report["lanes"]), 1)
        q = report["lanes"][0]
        self.assertEqual(q["items"], 2)
        self.assertEqual(q["passed"], 0)
        self.assertEqual(q["first_try"], 0)
        self.assertIsNone(q["output_per_pass"])
        self.assertEqual(q["median_seconds"], 10)
        self.assertEqual(q["median_output"], 20)
        self.assertEqual(report["failed"], [
            {"name": "z1", "run": "a", "why": ""},
            {"name": "z2", "run": "a", "why": "oracle said no"},
        ])

        done = self.run_cli(str(path), "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIsNone(json.loads(done.stdout)["lanes"][0]["output_per_pass"])

    def test_missing_file_exits_3_without_traceback(self):
        existing = self.write_records("ok.jsonl", sample_records())
        missing = self.dir / "does-not-exist.jsonl"
        for args in ([str(missing)], ["--json", str(missing)], [str(existing), str(missing)]):
            done = self.run_cli(*args)
            self.assertEqual(done.returncode, 3)
            self.assertNotIn("Traceback", done.stderr)
            self.assertTrue(done.stderr.strip())
            self.assertEqual(done.stdout, "")


if __name__ == "__main__":
    unittest.main()
