import glob
import gzip
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "core", "telemetry"))
import llmsurf_telemetry as T  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures", "telemetry")
HOOK = os.path.join(ROOT, "adapters", "claude-code", "telemetry", "plugin", "scripts", "hook.py")
COLLECTOR = os.path.join(ROOT, "bin", "llmsurf-collector")
EMIT = os.path.join(ROOT, "bin", "llmsurf-emit")
DATASET = os.path.join(ROOT, "bin", "llmsurf-dataset")

SECRETS = [
    "sk-ant-api03-FAKEFAKEFAKE1234567890abcdefXYZ",
    "ghp_FAKEFAKEFAKEFAKE1234567890abcdefghij",
    "Zk9qW3xLm2PvB7nQ4rT8yUc6HdJfA1sEoGiN5wXb0VtRzY",  # 46 chars aleatorios
    "fulano.da.silva@empresa-exemplo.com",
    "hunter2-value-of-env-AAA",
]


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def env_for(home, **extra):
    e = {k: v for k, v in os.environ.items() if not k.startswith(("LLMSURF_", "ORACFIT_"))}
    e.update(LLMSURF_HOME=home, LLMSURF_ORG="acme", LLMSURF_PROJECT="proj", FAKE_API_TOKEN=SECRETS[4])
    e.update(extra)
    return e


def all_text(home):
    out = []
    for p in glob.glob(os.path.join(home, "**", "*"), recursive=True):
        if os.path.isfile(p):
            with open(p, encoding="utf-8", errors="replace") as f:
                out.append(f.read())
    return "\n".join(out)


def read_events(home):
    evs = []
    for p in glob.glob(os.path.join(home, "telemetry", "*", "*", "*.jsonl")):
        with open(p, encoding="utf-8") as f:
            evs += [json.loads(l) for l in f if l.strip()]
    return evs


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="llmsurf-tel-")
        self.home = os.path.join(self.tmp, "data")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def hook(self, payload, level="metadados", **extra):
        # coletor inexistente: vai para o spool (porta fechada)
        env = env_for(self.home, LLMSURF_CAPTURE=level, LLMSURF_COLLECTOR_URL="http://127.0.0.1:%d" % free_port(), **extra)
        t0 = time.time()
        r = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, env=env)
        return r, (time.time() - t0) * 1000

    def drain(self):
        subprocess.run([sys.executable, COLLECTOR, "--drain"], env=env_for(self.home), check=True, capture_output=True)


class TestSchemaAndCost(Base):
    def test_valid_event_and_null_cost(self):
        for c in (None, 0, 0.0, "0", "", "abc"):
            ev = T.make_event("usage", harness="outro", session_id="s", cost_usd=c)
            self.assertIsNone(ev["cost_usd"], c)  # CA6
            self.assertEqual(T.validate(ev), [])
        ev = T.make_event("usage", harness="outro", session_id="s", cost_usd=0.0123)
        self.assertEqual(ev["cost_usd"], 0.0123)
        bad = dict(ev, cost_usd=0.0)
        self.assertTrue(T.validate(bad))
        self.assertTrue(T.validate(dict(ev, kind="inventado")))
        self.assertTrue(T.validate(dict(ev, extra=1)))

    def test_accept_turns_zero_cost_into_null(self):
        ev = T.make_event("usage", harness="outro", session_id="s")
        ev["cost_usd"] = 0.0
        self.assertIsNone(T.accept(ev)["cost_usd"])


class TestSegredos(Base):
    def _tudo(self, level):
        blob = "used %s and %s then %s mail %s FAKE_API_TOKEN=%s home=%s/x" % (
            SECRETS[0], SECRETS[1], SECRETS[2], SECRETS[3], SECRETS[4], os.path.expanduser("~"))
        env = env_for(self.home, LLMSURF_CAPTURE=level, LLMSURF_COLLECTOR_URL="http://127.0.0.1:%d" % free_port())
        # hook: prompt, a failing tool, answer
        for payload in (
            {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": blob, "cwd": self.tmp},
            {"hook_event_name": "PostToolUse", "session_id": "s1", "tool_name": "Bash", "tool_input": {"command": blob}, "tool_response": {"stdout": blob}},
            {"hook_event_name": "PostToolUseFailure", "session_id": "s1", "tool_name": "Bash", "tool_input": {}, "error": blob},
            {"hook_event_name": "Stop", "session_id": "s1", "last_assistant_message": blob},
        ):
            subprocess.run([sys.executable, HOOK], input=json.dumps(payload), text=True, env=env, capture_output=True)
        # emit CLI
        subprocess.run([sys.executable, EMIT, "error", "--session", "s2", "--tool", blob, "--model", SECRETS[2],
                        "--payload-json", json.dumps({"error": blob, "tool_output": blob})], env=env, capture_output=True)
        # HTTP straight to the collector, with a secret even in a free field
        port = free_port()
        p = subprocess.Popen([sys.executable, COLLECTOR, "--port", str(port)], env=env_for(self.home, LLMSURF_CAPTURE=level), stderr=subprocess.DEVNULL)
        try:
            for _ in range(50):
                try:
                    urllib.request.urlopen("http://127.0.0.1:%d/healthz" % port, timeout=1)
                    break
                except Exception:
                    time.sleep(0.1)
            ev = T.make_event("error", harness="outro", session_id="s3", tool=blob)
            ev["spec_ref"] = blob
            req = urllib.request.Request("http://127.0.0.1:%d/v1/events" % port, json.dumps(ev).encode(), {"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=3).read()
            doc = json.load(open(os.path.join(FIX, "otlp-logs-prompt.json")))
            for lr in doc["resourceLogs"][0]["scopeLogs"][0]["logRecords"]:
                if any(a["key"] == "prompt" for a in lr["attributes"]):
                    for a in lr["attributes"]:
                        if a["key"] == "prompt":
                            a["value"] = {"stringValue": blob}
            req = urllib.request.Request("http://127.0.0.1:%d/v1/logs" % port, json.dumps(doc).encode(), {"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=3).read()
        finally:
            p.terminate()
            p.wait(5)
        self.drain()

    def test_no_secret_at_any_level(self):  # CA2
        for level in ("metadados", "tracos", "completo"):
            self._tudo(level)
        txt = all_text(self.home)
        self.assertGreater(len(read_events(self.home)), 5)
        for s in SECRETS:
            self.assertNotIn(s, txt, "vazou: " + s[:12])
        self.assertNotIn(os.path.expanduser("~") + "/x", txt)
        self.assertIn("[REDACTED", txt)

    def test_niveis_de_captura(self):
        blob = "texto do prompt %s" % SECRETS[1]
        for level, expect in (("metadados", False), ("tracos", False), ("completo", True)):
            home = os.path.join(self.tmp, level)
            r, _ = self.hook({"hook_event_name": "UserPromptSubmit", "session_id": "s", "prompt": blob}, level=level,
                             LLMSURF_HOME=home)
            subprocess.run([sys.executable, COLLECTOR, "--drain"], env=env_for(home), check=True, capture_output=True)
            payloads = glob.glob(os.path.join(home, "telemetry", "*", "*", "payloads", "*.json"))
            self.assertEqual(bool(payloads), expect, level)
            if payloads:
                self.assertIn("texto do prompt", open(payloads[0]).read())
        # tracos keeps the error
        home = os.path.join(self.tmp, "tr")
        self.hook({"hook_event_name": "PostToolUseFailure", "session_id": "s", "tool_name": "Bash", "error": "Traceback boom"},
                  level="tracos", LLMSURF_HOME=home)
        subprocess.run([sys.executable, COLLECTOR, "--drain"], env=env_for(home), check=True, capture_output=True)
        self.assertTrue(glob.glob(os.path.join(home, "telemetry", "*", "*", "payloads", "*.json")))

    def test_entropy_keeps_normal_text(self):
        txt = "file core/telemetry/llmsurf_telemetry.py line 42 ran 3 tests in 0.4s"
        self.assertEqual(T.redact_text(txt), txt)
        self.assertEqual(T.redact_text("session 8d13c795-38ae-4173-965d-dd866a0c4adc"), "session 8d13c795-38ae-4173-965d-dd866a0c4adc")


class TestOtlp(Base):
    def test_fixture_real_vira_eventos_v1(self):  # CA3
        evs = []
        for n in ("otlp-logs-prompt.json", "otlp-logs-api-request.json"):
            evs += T.otlp_logs_to_events(json.load(open(os.path.join(FIX, n))))
        evs += T.otlp_metrics_to_events(json.load(open(os.path.join(FIX, "otlp-metrics.json"))))
        self.assertTrue(evs)
        for e in evs:
            e = {k: v for k, v in e.items() if k != "_payload"}
            self.assertEqual(T.validate(e), [], e)
        kinds = {e["kind"] for e in evs}
        self.assertIn("prompt", kinds)
        self.assertIn("usage", kinds)
        u = [e for e in evs if e["kind"] == "usage" and e["source"] == "otel" and e["tokens_in"] is not None][0]
        self.assertEqual((u["tokens_in"], u["tokens_out"], u["tokens_cache"]), (2, 54, 9064 + 29472))
        self.assertAlmostEqual(u["cost_usd"], 0.00601224, places=6)
        self.assertEqual(u["model"], "claude-haiku-5-5")
        self.assertEqual(u["harness_version"], "2.1.326")
        self.assertTrue(any(e["tokens_cache"] == 9064 for e in evs if e["source"] == "otel_metric"))

    def test_http_gzip_e_protobuf(self):
        port = free_port()
        p = subprocess.Popen([sys.executable, COLLECTOR, "--port", str(port)], env=env_for(self.home), stderr=subprocess.DEVNULL)
        try:
            for _ in range(50):
                try:
                    urllib.request.urlopen("http://127.0.0.1:%d/healthz" % port, timeout=1)
                    break
                except Exception:
                    time.sleep(0.1)
            raw = open(os.path.join(FIX, "otlp-logs-api-request.json"), "rb").read()
            req = urllib.request.Request("http://127.0.0.1:%d/v1/logs" % port, gzip.compress(raw),
                                         {"Content-Type": "application/json", "Content-Encoding": "gzip"})
            self.assertEqual(urllib.request.urlopen(req, timeout=3).status, 200)
            req = urllib.request.Request("http://127.0.0.1:%d/v1/logs" % port, b"\x00", {"Content-Type": "application/x-protobuf"})
            with self.assertRaises(urllib.error.HTTPError) as c:
                urllib.request.urlopen(req, timeout=3)
            self.assertEqual(c.exception.code, 415)
        finally:
            p.terminate()
            p.wait(5)
        self.assertTrue([e for e in read_events(self.home) if e["kind"] == "usage"])


class TestHooks(Base):
    def test_subagente_tem_parent_session_id(self):  # CA5
        main = "11111111-aaaa-bbbb-cccc-000000000001"
        r, _ = self.hook({"hook_event_name": "SubagentStop", "session_id": main, "agent_id": "agent-xyz",
                          "agent_type": "general-purpose", "agent_transcript_path": "/x", "last_assistant_message": "ok"})
        self.assertEqual(r.returncode, 0)
        self.drain()
        ev = [e for e in read_events(self.home) if e["kind"] == "subagent_end"][0]
        self.assertEqual(ev["parent_session_id"], main)
        self.assertEqual(ev["session_id"], "agent-xyz")
        self.assertEqual(ev["agent"], "subagente:general-purpose")
        self.assertEqual(T.validate(ev), [])

    def test_stopped_collector_neither_fails_nor_delays(self):  # CA7
        tempos = []
        for i in range(5):
            r, ms = self.hook({"hook_event_name": "SessionStart", "session_id": "s%d" % i, "source": "startup"})
            self.assertEqual(r.returncode, 0)
            self.assertEqual(r.stdout + r.stderr, "")
            tempos.append(ms)
        tempos.sort()
        self.assertLess(tempos[len(tempos) // 2], 200, tempos)
        with open(os.path.join(self.home, "spool", "spool.jsonl")) as f:
            n = len(f.read().splitlines())
        self.assertEqual(n, 5)
        self.drain()  # reenvio
        self.assertEqual(len([e for e in read_events(self.home) if e["kind"] == "session_start"]), 5)
        self.assertFalse(os.path.exists(os.path.join(self.home, "spool", "spool.jsonl")))

    def test_hook_survives_invalid_input(self):
        env = env_for(self.home)
        for inp in ("", "not json", "[1,2]", '{"hook_event_name":"Inexistente"}'):
            r = subprocess.run([sys.executable, HOOK], input=inp, capture_output=True, text=True, env=env)
            self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_desligado(self):
        r, _ = self.hook({"hook_event_name": "SessionStart", "session_id": "s"}, ORACFIT_TELEMETRY="0")
        self.assertFalse(os.path.exists(self.home))

    def test_ca8_nada_fora_de_local_share_llmsurf(self):
        fake = os.path.join(self.tmp, "fakehome")
        os.makedirs(fake)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("LLMSURF_", "ORACFIT_"))}
        env.update(HOME=fake, LLMSURF_COLLECTOR_URL="http://127.0.0.1:%d" % free_port())
        subprocess.run([sys.executable, HOOK], input=json.dumps({"hook_event_name": "SessionStart", "session_id": "s"}), text=True, env=env)
        subprocess.run([sys.executable, EMIT, "tool_result", "--session", "s"], env=env)
        subprocess.run([sys.executable, COLLECTOR, "--drain"], env=env, capture_output=True)
        files = [os.path.relpath(os.path.join(d, n), fake) for d, _, ns in os.walk(fake) for n in ns]
        self.assertTrue(files)
        for f in files:
            self.assertTrue(f.startswith(".local/share/llmsurf/"), f)


class TestCodexEDataset(Base):
    def test_importador_incremental(self):
        sd = os.path.join(self.tmp, "sessions")
        os.makedirs(sd)
        f = os.path.join(sd, "rollout-x.jsonl")
        recs = [
            {"timestamp": "2026-12-16T12:00:00.000Z", "type": "session_meta", "payload": {"session_id": "cx1", "cwd": "/tmp/proj", "cli_version": "0.165.0", "model_provider": "openai"}},
            {"timestamp": "2026-12-16T12:00:01.000Z", "type": "turn_context", "payload": {"model": "gpt-x"}},
            {"timestamp": "2026-12-16T12:00:02.000Z", "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "oi " + SECRETS[1]}]}},
            {"timestamp": "2026-12-16T12:00:03.000Z", "type": "response_item", "payload": {"type": "custom_tool_call", "call_id": "c1", "name": "exec", "input": "ls"}},
            {"timestamp": "2026-12-16T12:00:04.000Z", "type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "c1", "output": "ok"}},
            {"timestamp": "2026-12-16T12:00:05.000Z", "type": "token_usage_record", "payload": {"usage": {"input_tokens": 10, "output_tokens": 5, "cached_input_tokens": 3}}},
        ]
        with open(f, "w") as fh:
            for r in recs:
                fh.write(json.dumps(r) + "\n")
            fh.write('{"timestamp": "2026-12-16T12:00:06.000Z", "type": "event_msg", "payl')  # incomplete line
        sys.path.insert(0, os.path.join(ROOT, "adapters", "codex", "telemetry"))
        os.environ["LLMSURF_HOME"] = self.home
        os.environ["LLMSURF_ORG"] = "acme"
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ("LLMSURF_HOME", "LLMSURF_ORG")])
        import import_sessions as I
        got = []
        n1 = I.run(sd, sink=lambda ev: got.append(ev))
        self.assertEqual(n1, 5)
        n2 = I.run(sd, sink=lambda ev: got.append(ev))
        self.assertEqual(n2, 0)  # cursor: nothing is read twice
        with open(f, "a") as fh:
            fh.write('oad": {"type": "task_complete", "duration_ms": "50", "last_agent_message": "fim"}}\n')
        self.assertEqual(I.run(sd, sink=lambda ev: got.append(ev)), 1)
        kinds = [e["kind"] for e in got]
        self.assertEqual(kinds, ["session_start", "prompt", "tool_call", "tool_result", "usage", "handoff"])
        self.assertEqual(got[3]["tool"], "exec")
        self.assertIsNone(got[4]["cost_usd"])
        for e in got:
            self.assertEqual(T.validate({k: v for k, v in e.items() if k != "_payload"}), [])

    def test_export_dataset_por_dominio(self):
        env = env_for(self.home, LLMSURF_COLLECTOR_URL="http://127.0.0.1:%d" % free_port())
        def emit(*a):
            subprocess.run([sys.executable, EMIT] + list(a), env=env, check=True)
        emit("session_start", "--session", "A", "--harness", "claude-code", "--tag", "pagamentos")
        emit("tool_result", "--session", "A", "--harness", "claude-code", "--tool", "Bash", "--ok", "false", "--tag", "pagamentos")
        emit("tool_result", "--session", "A", "--harness", "claude-code", "--tool", "Bash", "--ok", "true", "--tag", "pagamentos")
        emit("usage", "--session", "A", "--harness", "claude-code", "--model", "haiku", "--tokens-in", "10", "--cost-usd", "0.01")
        emit("subagent_end", "--session", "B", "--parent", "A", "--harness", "claude-code")
        emit("tool_result", "--session", "B", "--parent", "A", "--harness", "claude-code", "--tool", "Edit", "--ok", "false")
        emit("session_start", "--session", "C", "--harness", "opencode")
        self.drain()
        out = os.path.join(self.tmp, "out")
        r = subprocess.run([sys.executable, DATASET, "export", "--org", "acme", "--desde", "2000-01-01", "--out", out],
                           env=env_for(self.home), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        man = json.load(open(os.path.join(out, "manifest.json")))
        self.assertEqual(set(man["domains"]), {"pagamentos", "proj"})
        s = [json.loads(l) for l in open(os.path.join(out, "pagamentos", "sessions.jsonl"))][0]
        self.assertEqual(s["session_id"], "A")
        self.assertEqual((s["n_errors"], s["n_unresolved_errors"], s["n_subagents"]), (2, 1, 1))  # the Bash error was solved; the Edit of the subagent was not
        self.assertEqual((s["label"], s["status"]), (0, "fail"))
        self.assertEqual(s["cost_usd"], 0.01)
        # --desde no futuro exclui tudo
        r = subprocess.run([sys.executable, DATASET, "export", "--org", "acme", "--desde", "2999-01-01", "--out", out + "2"],
                           env=env_for(self.home), capture_output=True, text=True)
        self.assertEqual(json.loads(r.stdout)["domains"], {})

    def test_usagebar(self):
        doc = {"entries": [{"id": "anthropic", "error": None, "metrics": [
            {"label": "Session (5h)", "percent": 35, "reset_at": "2026-12-18T00:40:00Z", "window_secs": 18000},
            {"label": "Extra usage", "percent": 0, "reset_at": None}]},
            {"id": "zai", "error": "x", "metrics": []}]}
        evs = T.usagebar_events(doc, org="acme")
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0]["quota"]["percent"], 35)
        self.assertEqual(T.validate({k: v for k, v in evs[0].items() if k != "_payload"}), [])


class TestCopias(unittest.TestCase):
    def test_copias_da_lib_iguais(self):
        src = open(os.path.join(ROOT, "core", "telemetry", "llmsurf_telemetry.py"), "rb").read()
        sch = open(os.path.join(ROOT, "core", "telemetry", "schema.json"), "rb").read()
        for d in ("adapters/claude-code/telemetry/plugin/scripts", "adapters/opencode/telemetry", "adapters/codex/telemetry"):
            self.assertEqual(open(os.path.join(ROOT, d, "llmsurf_telemetry.py"), "rb").read(), src, d)
            self.assertEqual(open(os.path.join(ROOT, d, "schema.json"), "rb").read(), sch, d)
        self.assertEqual(open(os.path.join(ROOT, "adapters/opencode/telemetry/emit.py"), "rb").read(),
                         open(os.path.join(ROOT, "bin/llmsurf-emit"), "rb").read())

    def test_plugin_hooks_json(self):
        h = json.load(open(os.path.join(ROOT, "adapters/claude-code/telemetry/plugin/hooks/hooks.json")))["hooks"]
        for e in ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "SubagentStop", "Stop", "PreCompact", "SessionEnd"):
            self.assertIn(e, h)


if __name__ == "__main__":
    unittest.main()
