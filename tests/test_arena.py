#!/usr/bin/env python3
"""Deterministic tests for the FreeLLMAPI client and the blind arena.

A fake FreeLLMAPI gateway runs on 127.0.0.1 (random port) inside the test:
no real provider, no internet. Run: bash tests/test-arena.sh
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))

import arena_battle as arena  # noqa: E402
import lib_local_telemetry as telemetry  # noqa: E402
from lib_freellmapi import Gateway, GatewayError, gateway_status, provider_allowed, require_loopback  # noqa: E402
from lib_spec_schema import validate_blueprint  # noqa: E402

GOOD = "=== FILE: src/example.ts ===\nexport const newName = 1;\n=== END ==="
BAD = "=== FILE: src/example.ts ===\nexport const oldName = 2;\n=== END ==="
ESCAPE = "=== FILE: ../evil.sh ===\nrm -rf /\n=== END ==="
EDIT = ("=== EDIT: src/example.ts ===\n<<<<<<< SEARCH\nexport const oldName = 1;\n=======\n"
        "export const newName = 1;\n>>>>>>> REPLACE\n=== END ===")
FUZZY = ("=== EDIT: src/example.ts ===\n<<<<<<< SEARCH\nconst missing = 0;\n=======\n"
         "export const newName = 1;\n>>>>>>> REPLACE\n=== END ===")
RENAME = ("=== RENAME: src/example.ts -> src/renamed.ts ===\n"
          "=== EDIT: src/renamed.ts ===\n<<<<<<< SEARCH\noldName\n=======\nnewName\n>>>>>>> REPLACE\n=== END ===")

# model -> (reply text, X-Routed-Via header value)
SCRIPT: dict[str, tuple[str, str]] = {
    "good-a": (GOOD, "groq/good-a"),
    "good-b": (GOOD, "good-b"),
    "bad-c": (BAD, "bad-c"),
    "sneaky-d": (GOOD, "other/frontier-x"),
    "escape-e": (ESCAPE, "escape-e"),
    "edit-f": (EDIT, "edit-f"),
    "fuzzy-g": (FUZZY, "fuzzy-g"),
    "rename-h": (RENAME, "rename-h"),
    "qwen-big": (GOOD, "ovh/Qwen-Big-A17B"),
}
CALLS: dict[str, int] = {}


class FakeGateway(BaseHTTPRequestHandler):
    def log_message(self, *_args: object) -> None:
        return

    def _send(self, payload: dict, routed: str = "") -> None:
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        if routed:
            self.send_header("X-Routed-Via", routed)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        data = [{"id": m, "name": m, "execution_status": "ready"} for m in [*SCRIPT, "flaky-k", "repair-j"]]
        data.append({"id": "no-key-z", "execution_status": "needsKey"})
        data.append({"id": "tired-x", "name": "Tired", "execution_status": "exhausted"})
        data.append({"id": "claude-sonnet-x", "name": "Sonnet slot (auto-routed to a free model)", "execution_status": "ready"})
        self._send({"data": data})

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers.get("Authorization") != "Bearer test-key":
            self.send_response(401)
            self.end_headers()
            return
        model = body["model"]
        CALLS[model] = CALLS.get(model, 0) + 1
        if model == "flaky-k" and CALLS[model] == 1:
            payload = json.dumps({"error": {"message": "rate limited", "retryAtMs": 1}}).encode()
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(payload)
            return
        if model == "flaky-k":
            text, routed = GOOD, "flaky-k"
        elif model == "repair-j":
            text, routed = (EDIT if len(body["messages"]) > 2 else FUZZY), "repair-j"
        else:
            text, routed = SCRIPT[model]
        self._send({"choices": [{"message": {"content": text}}]}, routed)


class ArenaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeGateway)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.gateway = Gateway(f"http://127.0.0.1:{cls.server.server_address[1]}", "test-key", timeout_s=5)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()

    def setUp(self) -> None:
        arena.SLEEP = lambda _seconds: None
        CALLS.clear()
        tmp = Path(tempfile.mkdtemp())
        self.workdir = tmp / "repo"
        (self.workdir / "src").mkdir(parents=True)
        (self.workdir / "src/example.ts").write_text("export const oldName = 1;\n")
        self.arena_dir = tmp / "arena"
        self.tel = str(tmp / "telemetry")
        self.spec = validate_blueprint({
            "id": "rename", "task_class": "MECANICO_TRANSFORM",
            "backend_contract": {"files": ["src/example.ts"]},
            "oracle": {"command": "grep -q newName src/example.ts"}})

    def battle(self, models: list[str], battle_id: str = "b1") -> arena.Battle:
        return arena.run_battle(self.spec, self.workdir, models, self.gateway, battle_id, self.arena_dir, self.tel, 10)

    # -- gateway client

    def test_loopback_only(self) -> None:
        require_loopback("http://localhost:3001")
        for url in ("http://example.com:3001", "http://10.0.0.5:3001", "https://api.openai.com"):
            with self.subTest(url=url), self.assertRaises(GatewayError):
                require_loopback(url)

    def test_ready_models_skips_needs_key(self) -> None:
        self.assertEqual(self.gateway.ready_models(),
                         sorted([*SCRIPT, "flaky-k", "repair-j", "claude-sonnet-x"]))

    def test_preflight_refuses_alias_exhausted_and_unknown_before_any_prompt(self) -> None:
        for bad, why in (("claude-sonnet-x", "routing alias"), ("tired-x", "exhausted"),
                         ("ghost-q", "not in the gateway catalog"), ("auto", "not in the gateway catalog")):
            CALLS.clear()
            with self.subTest(model=bad), self.assertRaisesRegex(arena.BattleError, why):
                self.battle([bad, "good-a"], f"pf-{bad}")
            self.assertEqual(CALLS, {})  # no quota spent

    def test_reroute_detection(self) -> None:
        self.assertFalse(self.gateway.chat("good-a", []).rerouted)
        self.assertTrue(self.gateway.chat("sneaky-d", []).rerouted)

    def test_gateway_status_never_leaks_the_key(self) -> None:
        key_file = Path(tempfile.mkdtemp()) / "freellmapi.key"
        key_file.write_text("test-key\n")
        key_file.chmod(0o600)
        with mock.patch.dict(os.environ, {"FREELLMAPI_KEY_FILE": str(key_file)}):
            status = gateway_status(self.gateway.base_url, ROOT / "data/free-provider-allowlist.json")
        self.assertTrue(status["reachable"])
        self.assertTrue(status["key_file"] and status["key_file_mode_ok"])
        self.assertEqual(status["counts"]["ready"], len(SCRIPT) + 3)
        self.assertEqual(status["counts"]["needsKey"], 1)
        self.assertNotIn("test-key", json.dumps(status))

    def test_gateway_status_flags_world_readable_key_and_missing_file(self) -> None:
        key_file = Path(tempfile.mkdtemp()) / "freellmapi.key"
        key_file.write_text("test-key\n")
        key_file.chmod(0o644)
        with mock.patch.dict(os.environ, {"FREELLMAPI_KEY_FILE": str(key_file)}):
            self.assertFalse(gateway_status(self.gateway.base_url, ROOT / "x.json")["key_file_mode_ok"])
        with mock.patch.dict(os.environ, {"FREELLMAPI_KEY_FILE": str(key_file) + ".missing"}):
            status = gateway_status(self.gateway.base_url, ROOT / "x.json")
        self.assertFalse(status["key_file"])
        self.assertEqual(status["models"], [])

    def test_gateway_status_refuses_remote_host(self) -> None:
        status = gateway_status("http://example.com:3001", ROOT / "x.json")
        self.assertIn("non-loopback", status["error"])
        self.assertFalse(status["reachable"])

    def test_allowlist_gate(self) -> None:
        deny = Path(tempfile.mkdtemp()) / "d.json"
        deny.write_text(json.dumps({"providers": ["opencode", "openrouter"]}))
        self.assertFalse(provider_allowed(deny))
        self.assertFalse(provider_allowed(deny.with_name("missing.json")))
        allow = Path(tempfile.mkdtemp()) / "a.json"
        allow.write_text(json.dumps({"providers": ["opencode", "freellmapi"]}))
        self.assertTrue(provider_allowed(allow))

    # -- battles

    def test_single_passer_wins_and_is_recorded(self) -> None:
        battle = self.battle(["good-a", "bad-c"])
        self.assertEqual(battle.status, "decided")
        self.assertEqual(battle.picked_by, "oracle")
        winner = next(c for c in battle.contestants if c.label == battle.winner_label)
        self.assertEqual(winner.model, "good-a")
        index = telemetry.load_index(self.tel)
        self.assertEqual(index["MECANICO_TRANSFORM|good-a"]["wins"], 1)
        self.assertEqual(index["MECANICO_TRANSFORM|bad-c"]["losses"], 1)
        self.assertIn("+export const newName", winner.diff)

    def test_rerouted_answer_is_discarded_not_credited(self) -> None:
        battle = self.battle(["sneaky-d", "bad-c"])
        sneaky = next(c for c in battle.contestants if c.model == "sneaky-d")
        self.assertTrue(sneaky.discarded)
        self.assertEqual(battle.status, "no_winner")
        self.assertNotIn("MECANICO_TRANSFORM|sneaky-d", telemetry.load_index(self.tel))

    def test_path_escape_is_rejected(self) -> None:
        battle = self.battle(["escape-e", "bad-c"])
        escape = next(c for c in battle.contestants if c.model == "escape-e")
        self.assertTrue(escape.reason.startswith("path_not_allowed"))
        self.assertFalse(escape.oracle_pass)

    def test_prompt_refuses_contract_files_outside_the_workdir(self) -> None:
        from lib_spec_schema import validate_blueprint
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            work.mkdir()
            (Path(tmp) / "secret.txt").write_text("PRIVATE\n", encoding="utf-8")
            for bad in (str(Path(tmp) / "secret.txt"), "../secret.txt"):
                spec = validate_blueprint({"id": "escape", "task_class": "MECANICO_TRANSFORM",
                                           "backend_contract": {"files": [bad], "interface": "x"}})
                with self.assertRaises(arena.BattleError):
                    arena.build_prompt(spec, work)

    def test_tie_needs_blind_pick_then_records(self) -> None:
        battle = self.battle(["good-a", "good-b", "bad-c"], "tie1")
        self.assertEqual(battle.status, "needs_pick")
        blind = json.loads((self.arena_dir / "tie1.json").read_text())
        self.assertNotIn("good-a", json.dumps(blind))  # judge cannot see model names
        self.assertNotIn("MECANICO_TRANSFORM|good-a", telemetry.load_index(self.tel))
        label = next(c.label for c in battle.contestants if c.model == "good-b")
        picked = arena.pick_winner("tie1", label, "opus", self.arena_dir, self.tel)
        self.assertEqual((picked.status, picked.picked_by), ("decided", "opus"))
        index = telemetry.load_index(self.tel)
        self.assertEqual(index["MECANICO_TRANSFORM|good-b"]["salvage_picks"], 1)
        self.assertEqual(index["MECANICO_TRANSFORM|good-a"]["salvage_picks"], 0)
        self.assertEqual(index["MECANICO_TRANSFORM|good-a"]["runs"], 1)
        self.assertEqual(index["MECANICO_TRANSFORM|bad-c"]["runs"], 1)

    def test_pick_rejects_non_passer_and_double_pick(self) -> None:
        battle = self.battle(["good-a", "good-b", "bad-c"], "tie2")
        loser = next(c.label for c in battle.contestants if c.model == "bad-c")
        with self.assertRaises(arena.BattleError):
            arena.pick_winner("tie2", loser, "opus", self.arena_dir, self.tel)
        winner = next(c.label for c in battle.contestants if c.model == "good-a")
        arena.pick_winner("tie2", winner, "opus", self.arena_dir, self.tel)
        with self.assertRaises(arena.BattleError):
            arena.pick_winner("tie2", winner, "opus", self.arena_dir, self.tel)

    def test_labels_are_deterministic_per_battle(self) -> None:
        models = ["good-a", "good-b", "bad-c"]
        self.assertEqual(arena.blind_labels(models, "x"), arena.blind_labels(list(reversed(models)), "x"))

    def test_oracle_that_already_passes_is_refused(self) -> None:
        (self.workdir / "src/example.ts").write_text("export const newName = 1;\n")
        with self.assertRaises(arena.BattleError):
            self.battle(["good-a", "bad-c"])

    def test_search_replace_edit_wins(self) -> None:
        battle = self.battle(["edit-f", "bad-c"], "e1")
        winner = next(c for c in battle.contestants if c.label == battle.winner_label)
        self.assertEqual(winner.model, "edit-f")
        self.assertIn("+export const newName = 1;", winner.diff)

    def test_search_that_does_not_match_fails_cleanly(self) -> None:
        battle = self.battle(["fuzzy-g", "bad-c"], "e2")
        fuzzy = next(c for c in battle.contestants if c.model == "fuzzy-g")
        self.assertTrue(fuzzy.reason.startswith("search_matched_0_times"))
        self.assertFalse(fuzzy.oracle_pass)
        # the raw text survives so the answer can be salvaged by hand
        self.assertIn("SEARCH", fuzzy.answer)

    def test_rename_then_edit(self) -> None:
        spec = validate_blueprint({
            "id": "rename-file", "task_class": "MECANICO_TRANSFORM",
            "backend_contract": {"files": ["src/example.ts", "src/renamed.ts"]},
            "oracle": {"command": "test ! -e src/example.ts && grep -q newName src/renamed.ts"}})
        battle = arena.run_battle(spec, self.workdir, ["rename-h", "bad-c"], self.gateway, "e3",
                                  self.arena_dir, self.tel, 10)
        winner = next(c for c in battle.contestants if c.label == battle.winner_label)
        self.assertEqual(winner.model, "rename-h")

    def test_hidden_oracle_files_are_overlaid_but_never_prompted(self) -> None:
        hidden = Path(tempfile.mkdtemp())
        (hidden / "hidden_check.sh").write_text("grep -q 'newName = 1' src/example.ts\n")
        spec = validate_blueprint({
            "id": "hidden", "task_class": "MECANICO_TRANSFORM",
            "backend_contract": {"files": ["src/example.ts"]},
            "oracle": {"command": "bash hidden_check.sh"}})
        prompt = json.dumps(arena.build_prompt(spec, self.workdir))
        self.assertNotIn("hidden_check", prompt)
        battle = arena.run_battle(spec, self.workdir, ["good-a", "bad-c"], self.gateway, "h1",
                                  self.arena_dir, self.tel, 10, hidden)
        self.assertEqual(battle.status, "decided")
        self.assertFalse((self.workdir / "hidden_check.sh").exists())

    def test_weak_oracle_that_accepts_emptied_files_is_refused(self) -> None:
        spec = validate_blueprint({
            "id": "weak", "task_class": "MECANICO_TRANSFORM",
            "backend_contract": {"files": ["src/example.ts"]},
            "oracle": {"command": "! grep -q oldName src/example.ts"}})
        with self.assertRaisesRegex(arena.BattleError, "emptied"):
            arena.run_battle(spec, self.workdir, ["good-a", "bad-c"], self.gateway, "w1",
                             self.arena_dir, self.tel, 10)

    def test_node_modules_is_linked_not_copied(self) -> None:
        (self.workdir / "node_modules" / "dep").mkdir(parents=True)
        (self.workdir / "node_modules" / "dep" / "index.js").write_text("x")
        dest = arena.make_copy(self.workdir, Path(tempfile.mkdtemp()) / "c")
        self.assertTrue((dest / "node_modules").is_symlink())
        self.assertTrue((dest / "node_modules" / "dep" / "index.js").is_file())

    def test_provider_spelling_of_same_model_is_not_a_reroute(self) -> None:
        self.assertFalse(self.gateway.chat("qwen-big", []).rerouted)
        battle = self.battle(["qwen-big", "bad-c"], "n1")
        winner = next(c for c in battle.contestants if c.label == battle.winner_label)
        self.assertEqual(winner.model, "qwen-big")

    def test_rate_limit_is_retried_not_discarded(self) -> None:
        battle = self.battle(["flaky-k", "bad-c"], "r1")
        flaky = next(c for c in battle.contestants if c.model == "flaky-k")
        self.assertFalse(flaky.discarded)
        self.assertTrue(flaky.oracle_pass)
        self.assertEqual(CALLS["flaky-k"], 2)

    def test_focus_shows_excerpts_of_large_files_only(self) -> None:
        big = "\n".join(f"line {i}" for i in range(2000))
        big = big.replace("line 10\n", "line 10 OldBrand\n").replace("line 12\n", "line 12 OldBrand\n")
        out = arena.render_file("big.ts", big, "OldBrand")
        self.assertIn("=== EXCERPTS: big.ts (2000 lines", out)
        self.assertEqual(out.count("@@ lines"), 1)  # two nearby matches merge into one window
        self.assertIn("@@ lines 8-16 @@", out)
        self.assertNotIn("line 500", out)
        self.assertIn("=== CURRENT: s.ts ===", arena.render_file("s.ts", "short OldBrand", "OldBrand"))
        self.assertIn("UNCHANGED", arena.render_file("big.ts", big.replace("OldBrand", ""), "OldBrand"))
        self.assertIn("=== CURRENT: big.ts ===", arena.render_file("big.ts", big, ""))

    def test_external_answers_are_judged_by_the_same_oracle(self) -> None:
        answers = {"model-x": GOOD, "model-y": BAD}
        battle = arena.judge_external(self.spec, self.workdir, answers, "x1", self.arena_dir, self.tel, 10,
                                      source="arena.ai")
        winner = next(c for c in battle.contestants if c.label == battle.winner_label)
        self.assertEqual((battle.status, winner.model, battle.source), ("decided", "model-x", "arena.ai"))
        rows = telemetry.read_runs(self.tel)
        self.assertEqual({r["hardware_tier"] for r in rows}, {"arena.ai"})
        self.assertEqual(CALLS, {})  # no gateway call at all
        self.assertEqual(arena.load_battle("x1", self.arena_dir).source, "arena.ai")

    def test_judge_cli_and_prompt_cli(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        spec_file = tmp / "spec.json"
        spec_file.write_text(json.dumps({"id": "rename", "task_class": "MECANICO_TRANSFORM",
                                         "backend_contract": {"files": ["src/example.ts"], "interface": "Rename oldName"},
                                         "oracle": {"command": "grep -q newName src/example.ts"}}))
        (tmp / "a.txt").write_text(GOOD)
        (tmp / "b.txt").write_text(BAD)
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            rc = arena.main(["--arena-dir", str(self.arena_dir), "--telemetry-dir", self.tel, "judge",
                             "--spec", str(spec_file), "--workdir", str(self.workdir), "--source", "arena.ai",
                             "--answer", f"m1={tmp / 'a.txt'}", "--answer", f"m2={tmp / 'b.txt'}", "--battle-id", "cli1"])
        payload = json.loads(out.getvalue())
        self.assertEqual((rc, payload["status"]), (0, "decided"))
        self.assertNotIn("m1", json.dumps(payload))  # still blind
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            arena.main(["prompt", "--spec", str(spec_file), "--workdir", str(self.workdir)])
        self.assertIn("Rename oldName", out.getvalue())
        self.assertIn("=== CURRENT: src/example.ts ===", out.getvalue())
        self.assertIn("Allowed paths: src/example.ts", out.getvalue())
        with self.assertRaises(arena.BattleError):
            arena.parse_answer_args(["no-equals-sign"])

    def test_invalid_focus_regex_is_a_spec_error(self) -> None:
        from lib_spec_schema import SpecError
        with self.assertRaises(SpecError):
            validate_blueprint({"id": "f", "task_class": "COPY", "backend_contract": {"focus": "(unclosed"}})

    def test_one_repair_round_after_a_bad_edit(self) -> None:
        battle = self.battle(["repair-j", "bad-c"], "p1")
        repaired = next(c for c in battle.contestants if c.model == "repair-j")
        self.assertTrue(repaired.oracle_pass)
        self.assertTrue(repaired.reason.startswith("repaired:"))
        self.assertEqual(CALLS["repair-j"], 2)

    def test_failed_repair_keeps_the_first_error(self) -> None:
        battle = self.battle(["fuzzy-g", "bad-c"], "p2")
        fuzzy = next(c for c in battle.contestants if c.model == "fuzzy-g")
        self.assertIn("repair_failed", fuzzy.reason)
        self.assertEqual(CALLS["fuzzy-g"], 2)

    def test_contestant_count_bounds(self) -> None:
        with self.assertRaises(arena.BattleError):
            self.battle(["good-a"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
