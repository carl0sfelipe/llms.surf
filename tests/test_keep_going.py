"""bin/keep-going.py: why a job stopped, and which stopped jobs a sweep may start again."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = str(ROOT / "bin" / "keep-going.py")


def stamp(**delta: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


class KeepGoing(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.jobs = self.dir / "jobs"
        self.report = self.dir / "quota.json"
        self.env = {**os.environ, "ORACFIT_JOBS_DIR": str(self.jobs), "ORACFIT_QUOTA_REPORT": str(self.report),
                    "ORACFIT_KEEP_GOING_LAUNCHER": "session"}  # never systemd in a test
        self.quota(10)

    def quota(self, percent: float | None, entry: str = "zai") -> None:
        rows = [] if percent is None else [{
            "id": entry, "status": "ready", "stale": False, "fetched_at": stamp(),
            "metrics": [{"label": "Session (5h)", "percent": percent, "reset_at": stamp(hours=2), "window_secs": 18000}]}]
        self.report.write_text(json.dumps({"entries": rows}))

    def tool(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        done = subprocess.run([sys.executable, TOOL, *args], env=self.env, capture_output=True, text=True, timeout=30)
        if check and done.returncode != 0:
            self.fail(f"{args}: exit {done.returncode}\n{done.stdout}\n{done.stderr}")
        return done

    def start(self, job: str, script: str, *more: str, approved: bool = True, verb: str = "run") -> int:
        flags = ["--approved"] if approved else []
        return self.tool(verb, "--id", job, "--title", f"title of {job}", "--provider", "zai", *flags, *more,
                         "--", "bash", "-c", script, check=False).returncode

    def job(self, job: str) -> dict:
        return json.loads((self.jobs / f"{job}.json").read_text())

    def edit(self, job: str, **fields: object) -> None:
        (self.jobs / f"{job}.json").write_text(json.dumps({**self.job(job), **fields}))

    def sweep(self, *more: str) -> dict:
        return json.loads(self.tool("sweep", "--json", *more).stdout)

    def settle(self, job: str, *states: str) -> dict:
        for _ in range(100):
            now = self.job(job)
            if now["state"] in states:
                return now
            time.sleep(0.05)
        self.fail(f"{job} stayed {now['state']}")

    def ids(self, rows: list[dict]) -> list[str]:
        return [row["id"] for row in rows]

    # why it stopped

    def test_success_is_done_even_when_the_log_talks_about_limits(self) -> None:
        self.assertEqual(self.start("a", "echo 'usage limit reached is handled now'"), 0)
        self.assertEqual(self.job("a")["state"], "done")

    def test_exit_75_and_quota_messages_are_quota(self) -> None:
        self.assertEqual(self.start("a", "exit 75"), 75)
        for name, line in {"b": "You've hit your limit · resets 8pm", "c": "Error 429: RESOURCE_EXHAUSTED",
                           "d": "Usage limit reached for 5 hour. Your limit will reset at 2030-01-01 10:00:00"}.items():
            self.assertEqual(self.start(name, f'echo "{line}"; exit 1'), 1)
            self.assertEqual((self.job(name)["state"], self.job(name)["reason"]), ("stopped", "quota"), line)

    def test_an_old_quota_line_far_up_the_log_is_not_the_reason(self) -> None:
        self.start("a", "echo 'usage limit reached'; seq 100; echo 'syntax error'; exit 1")
        self.assertEqual(self.job("a")["reason"], "error")

    def test_a_failing_done_check_is_not_done(self) -> None:
        self.start("a", "true", "--done-check", json.dumps(["test", "-e", str(self.dir / "result")]))
        self.assertEqual((self.job("a")["state"], self.job("a")["reason"]), ("stopped", "error"))

    def test_a_vanished_process_is_interrupted_and_a_reused_pid_does_not_fool_it(self) -> None:
        self.start("a", "exit 75")
        self.edit("a", state="running", reason="", pid=os.getpid(), pid_start="1")
        self.quota(99)
        self.sweep()
        self.assertEqual((self.job("a")["state"], self.job("a")["reason"]), ("stopped", "interrupted"))

    def runner(self, job: str, script: str) -> subprocess.Popen:
        """A run in the background, returned once its command has started."""
        started = subprocess.Popen([sys.executable, TOOL, "run", "--id", job, "--title", job, "--provider", "zai",
                                    "--approved", "--", "bash", "-c", script], env=self.env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            if (self.jobs / f"{job}.json").exists() and self.job(job).get("child"):
                return started
            time.sleep(0.05)
        self.fail("the command never started")

    def test_a_command_that_outlives_its_runner_is_not_started_twice(self) -> None:
        starts = self.dir / "starts"
        runner = self.runner("a", f"echo x >> {starts}; sleep 1.5; true")
        runner.kill()
        runner.wait()
        self.assertEqual(self.ids(self.sweep()["running"]), ["a"])
        self.assertEqual(self.start("a", "true"), 2)
        self.assertEqual(starts.read_text(), "x\n")
        time.sleep(1.6)
        self.assertEqual(self.ids(self.sweep()["resumed"]), ["a"])
        self.settle("a", "done")
        self.assertEqual(starts.read_text(), "x\nx\n")

    def test_stopping_the_runner_stops_everything_the_command_started(self) -> None:
        late = self.dir / "late"
        runner = self.runner("a", f"bash -c 'sleep 1; touch {late}'; true")
        runner.terminate()
        runner.wait()
        time.sleep(1.2)
        self.assertFalse(late.exists())
        self.assertEqual((self.job("a")["state"], self.job("a")["reason"]), ("stopped", "interrupted"))

    def test_job_files_are_private(self) -> None:
        self.start("a", "true")
        self.assertEqual((self.jobs / "a.json").stat().st_mode & 0o077, 0)

    def test_a_job_id_cannot_leave_the_folder(self) -> None:
        self.assertNotEqual(self.start("../evil", "true"), 0)
        self.assertFalse((self.dir / "evil.json").exists())

    # what comes back

    def test_quota_stop_waits_and_then_comes_back_and_finishes(self) -> None:
        flag = self.dir / "flag"
        self.start("a", f"test -e {flag} || {{ touch {flag}; exit 75; }}")
        self.quota(100)
        self.assertEqual(self.ids(self.sweep()["waiting_quota"]), ["a"])
        self.assertEqual(self.job("a")["state"], "stopped")
        self.quota(3)
        self.assertEqual(self.ids(self.sweep()["resumed"]), ["a"])
        self.assertEqual(len(self.settle("a", "done")["resumes"]), 1)
        self.assertEqual(self.sweep()["resumed"], [])

    def test_the_resume_command_is_used_in_the_same_folder(self) -> None:
        self.start("a", "exit 75", "--cwd", str(self.dir), "--resume-command", json.dumps(["bash", "-c", "pwd > resumed"]))
        self.sweep()
        self.settle("a", "done")
        self.assertEqual(Path((self.dir / "resumed").read_text().strip()).resolve(), self.dir.resolve())

    def test_adopt_takes_in_work_that_stopped_before(self) -> None:
        self.assertEqual(self.start("old", "true", "--reason", "quota", verb="adopt"), 0)
        self.assertEqual((self.job("old")["state"], self.job("old")["reason"]), ("stopped", "quota"))
        self.assertEqual(self.ids(self.sweep()["resumed"]), ["old"])

    def test_adopt_does_not_overwrite_a_known_job(self) -> None:
        self.start("a", "true")
        self.assertNotEqual(self.start("a", "exit 75", "--reason", "quota", verb="adopt"), 0)
        self.assertEqual(self.job("a")["state"], "done")

    def test_without_a_reading_a_quota_stop_waits_five_hours_or_its_own_time(self) -> None:
        self.start("a", "exit 75")
        self.quota(None)
        self.assertEqual(self.ids(self.sweep()["waiting_quota"]), ["a"])
        self.edit("a", ended_at=stamp(hours=-6))
        self.assertEqual(self.ids(self.sweep("--dry-run")["resumed"]), ["a"])
        self.edit("a", retry_at=stamp(hours=1))
        self.assertEqual(self.sweep("--dry-run")["resumed"], [])

    def test_dry_run_starts_nothing(self) -> None:
        self.start("a", "exit 75")
        self.assertEqual(self.ids(self.sweep("--dry-run")["resumed"]), ["a"])
        self.assertEqual((self.job("a")["state"], self.job("a")["resumes"]), ("stopped", []))

    # what stays

    def test_held_waiting_and_unapproved_jobs_never_start(self) -> None:
        for name in ("held", "asks", "maybe"):
            self.start(name, "exit 75", approved=name != "maybe")
        self.tool("hold", "held", "--why", "after the launch")
        self.tool("ask", "asks", "Blue or green?")
        out = self.sweep()
        self.assertEqual((out["resumed"], self.ids(out["held"]), self.ids(out["needs_owner"]), self.ids(out["not_approved"])),
                         ([], ["held"], ["asks"], ["maybe"]))
        self.assertIn("Blue or green?", out["needs_owner"][0]["why"])
        self.tool("release", "held")
        self.assertEqual(self.ids(self.sweep()["resumed"]), ["held"])

    def test_an_answer_makes_it_resumable(self) -> None:
        self.start("a", "exit 75")
        self.tool("ask", "a", "Which?")
        self.tool("answer", "a")
        self.assertEqual(self.ids(self.sweep()["resumed"]), ["a"])

    def test_holding_a_running_job_survives_its_end(self) -> None:
        worker = subprocess.Popen([sys.executable, TOOL, "run", "--id", "a", "--title", "t", "--provider", "zai", "--approved",
                                   "--", "bash", "-c", "sleep 1; exit 75"], env=self.env)
        for _ in range(100):
            if (self.jobs / "a.json").exists() and self.job("a")["state"] == "running":
                break
            time.sleep(0.02)
        self.tool("hold", "a")
        worker.wait(timeout=20)
        self.assertEqual(self.job("a")["state"], "held")
        self.assertEqual(self.sweep()["resumed"], [])

    def test_the_pause_file_stops_every_resume(self) -> None:
        self.start("a", "exit 75")
        (self.jobs / "PAUSE").touch()
        out = self.sweep()
        self.assertEqual((out["paused"], out["resumed"]), (True, []))

    def test_owner_list_changes_are_said_once(self) -> None:
        self.start("a", "exit 75")
        self.assertFalse(self.sweep("--dry-run")["needs_owner_changed"])
        self.tool("ask", "a", "Which?")
        self.assertTrue(self.sweep()["needs_owner_changed"])
        self.assertFalse(self.sweep()["needs_owner_changed"])

    # no loop of spending

    def test_an_error_is_tried_once_more_then_needs_attention(self) -> None:
        self.start("a", "echo \"boom at $(date +%s%N)\"; exit 3")
        self.assertEqual(self.sweep()["resumed"], [])
        self.edit("a", ended_at=stamp(minutes=-11), short_runs=0)
        self.assertEqual(self.ids(self.sweep()["resumed"]), ["a"])
        self.settle("a", "attention")
        self.edit("a", ended_at=stamp(days=-2))
        out = self.sweep()
        self.assertEqual((out["resumed"], self.ids(out["attention"])), ([], ["a"]))

    def test_two_short_runs_in_a_row_need_attention(self) -> None:
        self.start("a", "exit 75")
        self.sweep()
        self.assertEqual(self.settle("a", "attention")["short_runs"], 2)

    def test_four_starts_a_day_is_the_limit(self) -> None:
        self.start("a", "exit 75")
        self.edit("a", short_runs=0, resumes=[stamp(hours=-h) for h in (20, 12, 6, 1)])
        out = self.sweep()
        self.assertEqual((out["resumed"], self.ids(out["attention"])), ([], ["a"]))
        self.edit("a", state="stopped", reason="quota", resumes=[stamp(hours=-h) for h in (30, 12, 6, 1)])
        self.assertEqual(self.ids(self.sweep("--dry-run")["resumed"]), ["a"])

    def test_one_start_per_provider_and_the_oldest_first(self) -> None:
        for name, hours in (("new", 1), ("old", 9)):
            self.start(name, "exit 75", "--resume-command", json.dumps(["sleep", "2"]))
            self.edit(name, ended_at=stamp(hours=-hours))
        self.assertEqual(self.ids(self.sweep()["resumed"]), ["old"])
        self.settle("old", "running")
        self.assertEqual(self.sweep()["resumed"], [])
        self.settle("old", "done")

    def test_sweeps_at_the_same_time_start_a_job_once(self) -> None:
        count = self.dir / "count"
        self.start("a", "exit 75", "--resume-command", json.dumps(["bash", "-c", f"echo x >> {count}; sleep 1"]))
        several = [subprocess.Popen([sys.executable, TOOL, "sweep", "--json"], env=self.env, stdout=subprocess.PIPE) for _ in range(6)]
        for one in several:
            one.communicate(timeout=30)
        self.settle("a", "done")
        self.assertEqual(count.read_text().count("x"), 1)

    def test_running_the_same_id_twice_is_refused(self) -> None:
        first = subprocess.Popen([sys.executable, TOOL, "run", "--id", "a", "--title", "t", "--provider", "zai",
                                  "--", "sleep", "2"], env=self.env)
        for _ in range(100):
            if (self.jobs / "a.json").exists() and self.job("a")["state"] == "running":
                break
            time.sleep(0.02)
        self.assertNotEqual(self.start("a", "true"), 0)
        self.assertEqual(first.wait(timeout=20), 0)

    def test_a_broken_job_file_does_not_stop_the_others(self) -> None:
        self.start("a", "exit 75")
        (self.jobs / "bad.json").write_text("{")
        self.assertEqual(self.ids(self.sweep()["resumed"]), ["a"])


if __name__ == "__main__":
    unittest.main()
