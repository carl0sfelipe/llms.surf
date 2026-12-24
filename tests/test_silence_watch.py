#!/usr/bin/env python3
"""bin/silence-watch.py: the rule, and real processes with a real socket."""
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "bin" / "silence-watch.py"
spec = importlib.util.spec_from_file_location("silence_watch", TOOL)
sw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sw)

CLIENT = """
import socket, subprocess, sys, time
open("/proc/self/comm", "w").write("fakeclient")
s = socket.create_connection(("127.0.0.1", int(sys.argv[1])))
if sys.argv[2] == "tool": subprocess.Popen(["sleep", "30"])
time.sleep(30)
"""


class Rule(unittest.TestCase):
    def test_cases(self):
        c = lambda **k: sw.classify(1000, 300, **{**dict(tool=False, output_at=None, network_age=None, last_alive=None), **k})
        self.assertEqual(c(tool=True, output_at=1)[0], "tool")
        self.assertEqual(c(output_at=990)[0], "active")
        self.assertEqual(c(output_at=100, network_age=2)[0], "active")   # thinking: bytes, no text
        self.assertEqual(c(output_at=900)[0], "silent")
        self.assertEqual(c(output_at=100, network_age=400), ("stalled", 400))
        self.assertEqual(c(output_at=100, network_age=900, last_alive=950)[0], "active")  # tool just ended
        self.assertEqual(c()[0], "unknown")


class Processes(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.server = socket.create_server(("127.0.0.1", 0))
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            subprocess.run(["pkill", "-P", str(p.pid)], check=False)
            p.kill(); p.wait()
        self.server.close()
        shutil.rmtree(self.dir)

    def start(self, mode="model"):
        script = self.dir / "client.py"
        script.write_text(CLIENT)
        out = self.dir / "out"
        out.write_text("x")
        os.utime(out, (time.time() - 900,) * 2)
        runner = subprocess.Popen(["bash", "-c", f"{sys.executable} {script} {self.server.getsockname()[1]} {mode}; "
                                   f"echo $? > {self.dir}/rc; sleep 30"])
        self.procs.append(runner)
        self.conn, _ = self.server.accept()
        time.sleep(0.6)
        return runner, out

    def run_tool(self, runner, out, *extra):
        r = subprocess.run([sys.executable, TOOL, "--pid", str(runner.pid), "--output", str(out),
                            "--client", "fakeclient", *extra], capture_output=True, text=True, timeout=30)
        return r.returncode, json.loads(r.stdout)

    def test_stalled_is_killed_and_runner_survives(self):
        runner, out = self.start()
        self.conn.send(b"x")
        time.sleep(1.5)
        code, res = self.run_tool(runner, out, "--limit", "1", "--kill")
        self.assertEqual((code, res["state"], res["killed"], res["waiting_on"]), (3, "stalled", True, "model"))
        time.sleep(0.3)
        self.assertIsNone(runner.poll())
        self.assertNotEqual((self.dir / "rc").read_text().strip(), "0")

    def test_bytes_from_model_keep_it_alive(self):
        runner, out = self.start()
        time.sleep(1.2)
        self.conn.send(b"token")
        code, res = self.run_tool(runner, out, "--limit", "1", "--kill")
        self.assertEqual((code, res["state"], res["killed"]), (0, "active", False))

    def test_running_command_is_never_killed(self):
        runner, out = self.start("tool")
        time.sleep(1.2)
        code, res = self.run_tool(runner, out, "--limit", "1", "--kill")
        self.assertEqual((code, res["state"], res["killed"]), (0, "tool", False))

    def test_state_of_another_client_is_ignored(self):
        runner, out = self.start()
        time.sleep(1.2)
        state = self.dir / "state"
        state.write_text(json.dumps({"client": 1, "last_alive": time.time()}))
        self.assertEqual(self.run_tool(runner, out, "--limit", "1", "--state", str(state))[1]["state"], "stalled")

    def test_unknown_client_is_not_killed(self):
        runner, out = self.start()
        r = subprocess.run([sys.executable, TOOL, "--pid", str(runner.pid), "--output", str(out), "--client", "other",
                            "--limit", "1", "--kill"], capture_output=True, text=True)
        self.assertEqual(json.loads(r.stdout)["state"], "unknown")


if __name__ == "__main__":
    unittest.main()
