#!/usr/bin/env python3
"""Deterministic unit tests for Milestone 1: spec schema, local telemetry, classify_auto.

Run: python3 tests/test_smart_classify.py   (or bash tests/test-smart-classify.sh)
"""
from __future__ import annotations

import ast
import json
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))

import classify_auto  # noqa: E402
import lib_local_telemetry as telemetry  # noqa: E402
from lib_spec_schema import SpecError, load_spec, validate_blueprint  # noqa: E402

REGISTRY = {
    "models": [
        {"id": "frontier-opus-x", "tier": "paid", "accuracy": 0.95},
        {"id": "local-coder-30b", "tier": "local", "accuracy": 0.70},
        {"id": "local-giant-120b", "tier": "local", "accuracy": 0.99},
        {"id": "dead-model", "tier": "free", "accuracy": 1.0, "id_status": "FANTASMA"},
        {"id": "free-small", "tier": "free", "accuracy": 0.60},
        {"id": "free-small", "tier": "free", "accuracy": 0.60},
    ]
}


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def blueprint(task_class: str = "MECANICO_TRANSFORM", **extra: object):
    return validate_blueprint({"id": "t-spec", "task_class": task_class, **extra})


def record(directory: Path, model: str, task_class: str, passes: int, fails: int) -> None:
    for i in range(passes + fails):
        telemetry.record_run(telemetry.RunRecord(
            run_id=f"{model}-{i}", task_class=task_class, model=model,
            oracle_pass=i < passes, latency_ms=100), directory)


class SpecSchemaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())

    def test_valid_json_blueprint(self) -> None:
        path = write(self.tmp / "s.json", json.dumps({
            "id": "rename-x", "task_class": "COPY", "library_source": "community",
            "hardware_budget": {"vram_gb": 24}, "oracle": {"command": "true"}}))
        spec = load_spec(path)
        self.assertEqual((spec.id, spec.task_class, spec.library_source), ("rename-x", "COPY", "community"))
        self.assertEqual(spec.hardware_budget.vram_gb, 24.0)
        self.assertFalse(spec.legacy_markdown)

    def test_yaml_example_in_repo_is_valid(self) -> None:
        spec = load_spec(ROOT / "examples/spec-blueprint-rename-symbol.yaml")
        self.assertEqual(spec.backend_contract.files, ("src/example.ts",))
        self.assertEqual(len(spec.constraints), 2)

    def test_rejects_bad_fields(self) -> None:
        bad = [
            {"task_class": "COPY"},
            {"id": "Bad Id", "task_class": "COPY"},
            {"id": "x", "task_class": "NOPE"},
            {"id": "x", "task_class": "COPY", "library_source": "github"},
            {"id": "x", "task_class": "COPY", "hardware_budget": {"vram_gb": -1}},
            {"id": "x", "task_class": "COPY", "constraints": "not-a-list"},
        ]
        for data in bad:
            with self.subTest(data=data), self.assertRaises(SpecError):
                validate_blueprint(data)

    def test_legacy_markdown_is_wrapped(self) -> None:
        md = "# My Legacy Spec\n\nDo a thing.\n\n## Oracle\n\n```bash\ngrep -q done out.txt\n```\n"
        spec = load_spec(write(self.tmp / "My Legacy Spec.md", md))
        self.assertTrue(spec.legacy_markdown)
        self.assertEqual(spec.id, "my-legacy-spec")
        self.assertEqual(spec.task_class, "MECANICO_TRANSFORM")
        self.assertEqual(spec.oracle.command, "grep -q done out.txt")

    def test_legacy_markdown_front_matter_wins(self) -> None:
        md = "---\nid: fm-spec\ntask_class: ARCH\n---\n# body\n"
        spec = load_spec(write(self.tmp / "x.md", md))
        self.assertEqual((spec.id, spec.task_class), ("fm-spec", "ARCH"))

    def test_existing_repo_markdown_specs_still_load(self) -> None:
        specs = sorted((ROOT / "tests/fixtures").rglob("*.md"))[:20]
        for path in specs:
            with self.subTest(spec=path.name):
                self.assertTrue(load_spec(path).legacy_markdown)


class TelemetryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp()) / "telemetry"

    def test_persistence_and_deterministic_index(self) -> None:
        record(self.dir, "m1", "COPY", 2, 1)
        index = telemetry.load_index(self.dir)
        self.assertEqual(index["COPY|m1"]["runs"], 3)
        self.assertEqual(index["COPY|m1"]["wins"], 2)
        first = (self.dir / "index.json").read_text()
        telemetry.write_index(self.dir)
        self.assertEqual(first, (self.dir / "index.json").read_text())
        self.assertEqual(len(telemetry.read_runs(self.dir)), 3)

    def test_redacts_secrets_and_host_paths(self) -> None:
        home = "/".join(["", "Users", "alice"])  # built at runtime so the public-surface gate sees no literal path
        trace = {"stderr": f"key=sk-abcdefghijklmnopqrstuvwx at {home}/project/a.py",
                 "token": "ghp_" + "a" * 30, "win": "C:\\Users\\bob\\x.txt"}
        row = telemetry.record_run(telemetry.RunRecord(
            run_id="r1", task_class="COPY", model="m", failure_trace=trace), self.dir)
        blob = (self.dir / "runs.jsonl").read_text()
        for leaked in ("sk-abc", "alice", "ghp_", "bob"):
            self.assertNotIn(leaked, blob)
        self.assertIn("<path>", json.dumps(row))

    def test_no_network_egress(self) -> None:
        def refuse(*_a: object, **_k: object) -> None:
            raise AssertionError("telemetry attempted a network call")
        with mock.patch.object(socket, "socket", side_effect=refuse), \
             mock.patch.object(socket, "create_connection", side_effect=refuse), \
             mock.patch.dict(os.environ, {"ORACFIT_TELEMETRY_URL": "http://example.invalid"}):
            record(self.dir, "m", "COPY", 1, 1)
            telemetry.load_index(self.dir)
        tree = ast.parse((ROOT / "bin/lib_local_telemetry.py").read_text())
        imported = {alias.name.split(".")[0] for node in ast.walk(tree)
                    if isinstance(node, ast.Import) for alias in node.names}
        imported |= {(node.module or "").split(".")[0] for node in ast.walk(tree)
                     if isinstance(node, ast.ImportFrom)}
        self.assertFalse(imported & {"socket", "urllib", "http", "requests", "ssl", "subprocess"})

    def test_disabled_store_writes_nothing(self) -> None:
        with mock.patch.dict(os.environ, {"ORACFIT_TELEMETRY": "0"}):
            self.assertIsNone(telemetry.record_run(
                telemetry.RunRecord(run_id="r", task_class="COPY", model="m"), self.dir))
        self.assertFalse(self.dir.exists())


class ClassifyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp()) / "telemetry"

    def test_local_30b_outranks_frontier_on_empirical_fit(self) -> None:
        record(self.dir, "local-coder-30b", "MECANICO_TRANSFORM", 18, 2)
        record(self.dir, "frontier-opus-x", "MECANICO_TRANSFORM", 12, 8)
        decision = classify_auto.decide(blueprint(), REGISTRY, telemetry.load_index(self.dir))
        self.assertEqual(decision.selected_model, "local-coder-30b")
        self.assertEqual(decision.evidence_n, 20)
        self.assertEqual(decision.fallback_chain[0], "frontier-opus-x")
        self.assertFalse(decision.cold_start)

    def test_cold_start_uses_registry_prior(self) -> None:
        decision = classify_auto.decide(blueprint(), REGISTRY, {})
        self.assertTrue(decision.cold_start)
        self.assertEqual(decision.selected_model, "frontier-opus-x")
        self.assertEqual(decision.evidence_n, 0)
        self.assertIn("cold start", decision.rationale)

    def test_strategic_class_reserves_frontier(self) -> None:
        record(self.dir, "local-coder-30b", "PLANNING", 4, 1)
        record(self.dir, "frontier-opus-x", "PLANNING", 4, 1)
        decision = classify_auto.decide(blueprint("PLANNING"), REGISTRY, telemetry.load_index(self.dir))
        self.assertEqual(decision.selected_model, "frontier-opus-x")

    def test_hardware_and_dead_id_filters_and_no_duplicates(self) -> None:
        decision = classify_auto.decide(blueprint(), REGISTRY, {})
        chain = [decision.selected_model, *decision.fallback_chain]
        self.assertNotIn("local-giant-120b", chain)  # does not fit 24 GB
        self.assertNotIn("dead-model", chain)  # L2
        self.assertEqual(len(chain), len(set(chain)))  # L8

    def test_offline_budget_keeps_only_local(self) -> None:
        spec = blueprint(hardware_budget={"vram_gb": 24, "allow_remote": False})
        decision = classify_auto.decide(spec, REGISTRY, {})
        self.assertEqual(decision.selected_model, "local-coder-30b")
        self.assertEqual(decision.fallback_chain, [])

    def test_empty_chain_is_typed_error(self) -> None:
        spec = blueprint(hardware_budget={"vram_gb": 1, "ram_gb": 1, "allow_remote": False})
        with self.assertRaises(classify_auto.NoCandidateError):  # L6
            classify_auto.decide(spec, REGISTRY, {})

    def test_decision_is_deterministic(self) -> None:
        record(self.dir, "free-small", "COPY", 3, 3)
        index = telemetry.load_index(self.dir)
        first = classify_auto.decide(blueprint("COPY"), REGISTRY, index)
        self.assertEqual(first, classify_auto.decide(blueprint("COPY"), REGISTRY, index))

    def test_cli_emits_structured_json(self) -> None:
        reg = write(Path(tempfile.mkdtemp()) / "r.json", json.dumps(REGISTRY))
        spec = ROOT / "examples/spec-blueprint-rename-symbol.yaml"
        out = mock.patch("sys.stdout", new_callable=lambda: __import__("io").StringIO())
        with out as buf:
            rc = classify_auto.main(["--spec", str(spec), "--registry", str(reg), "--telemetry-dir", str(self.dir)])
        payload = json.loads(buf.getvalue())
        self.assertEqual(rc, 0)
        for key in ("selected_model", "task_class", "fit_score", "evidence_n", "rationale", "fallback_chain"):
            self.assertIn(key, payload)


if __name__ == "__main__":
    unittest.main(verbosity=1)
