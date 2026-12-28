#!/usr/bin/env python3
"""Cockpit waste detection: real logs -> permission / timeout / quota / silent stop / unidentified.

The reader must be tolerant of torn JSONL lines and must classify only from evidence in the record:
a failure whose text proves nothing stays "unidentified", and a silent stop is an in-progress entry
whose last update is older than the documented ceiling, never a guessed cause.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

# executors() records readings: never in the owner's real cache
os.environ["XDG_CACHE_HOME"] = tempfile.mkdtemp(prefix="cockpit-test-")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))

import lib_cockpit as cc  # noqa: E402
import lib_pacing_sources as ps  # noqa: E402

NOW = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class ClassifyFailure(unittest.TestCase):
    """The cause is proven only by text in the record."""

    def test_permission(self):
        self.assertEqual(cc._classify_failure("permission denied reading /root"), "permission")
        self.assertEqual(cc._classify_failure("EACCES opening the report"), "permission")
        self.assertEqual(cc._classify_failure("opencode recusou ler fora da pasta (external_directory)"),  # english-ok: the queue's own error text
                         "permission")

    def test_timeout(self):
        self.assertEqual(cc._classify_failure("timeout after 1800 s"), "timeout")
        self.assertEqual(cc._classify_failure("stopped after 10800 s"), "timeout")

    def test_quota(self):
        self.assertEqual(cc._classify_failure("quota exhausted"), "quota")
        self.assertEqual(cc._classify_failure("rate limit: 429 too many requests"), "quota")
        self.assertEqual(cc._classify_failure("cota de 5 h esgotada (reset 22:37)"), "quota")  # english-ok: the queue's own error text

    def test_unidentified(self):
        self.assertEqual(cc._classify_failure("exit 1"), "unidentified")
        self.assertEqual(cc._classify_failure(""), "unidentified")


class WasteFromStore(unittest.TestCase):
    """Failed and silently stopped delegations from delegations.jsonl."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.logs = Path(self.tmp.name) / "logs"
        self.logs.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _line(self, rec):
        with (self.logs / "delegations.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")

    def _failed(self, did="d-1", agent="glm", model="glm-5.4", title="task", summary="",
                steps=(), failed_at=None):
        start = iso(NOW - timedelta(hours=1))
        self._line({"v": 1, "ts": start, "op": "create", "id": did, "title": title,
                    "agent": agent, "model": model, "source": "mcp"})
        self._line({"v": 1, "ts": start, "op": "state", "id": did, "state": "running"})
        for text in steps:
            self._line({"v": 1, "ts": iso(NOW - timedelta(minutes=30)), "op": "step",
                        "id": did, "text": text})
        self._line({"v": 1, "ts": failed_at or iso(NOW - timedelta(minutes=10)), "op": "state",
                    "id": did, "state": "failed", "summary": summary})

    def test_permission_failure(self):
        self._failed(summary="opencode recusou ler fora da pasta")  # english-ok: queue error text
        w = cc.wastes(self.logs, now=NOW)
        self.assertEqual(len(w["items"]), 1)
        it = w["items"][0]
        self.assertEqual((it["kind"], it["executor"], it["task"], it["source"]),
                         ("permission", "glm", "task", "store"))
        self.assertEqual(it["at"], iso(NOW - timedelta(minutes=10)))
        self.assertEqual(it["event"], "opencode recusou ler fora da pasta")  # english-ok: evidence kept verbatim

    def test_timeout_from_a_step_not_the_summary(self):
        self._failed(summary="GLM Coding Plan glm-5.4: exit 137, usage not reported",
                     steps=["stopped after 10800 s", "engine exit 137 after 180.0 min (usage not reported)"])
        w = cc.wastes(self.logs, now=NOW)
        self.assertEqual(w["items"][0]["kind"], "timeout")
        self.assertEqual(w["items"][0]["executor"], "glm")

    def test_quota_failure(self):
        self._failed(summary="quota exhausted for the 5-hour window")
        w = cc.wastes(self.logs, now=NOW)
        self.assertEqual(w["items"][0]["kind"], "quota")

    def test_failure_without_provable_cause_is_unidentified(self):
        self._failed(summary="engine exit 1, usage not reported")
        w = cc.wastes(self.logs, now=NOW)
        self.assertEqual(w["items"][0]["kind"], "unidentified")

    def test_silent_stop_from_a_running_entry(self):
        start = NOW - timedelta(hours=2)
        self._line({"v": 1, "ts": iso(start), "op": "create", "id": "d-s", "title": "stuck",
                    "agent": "deepseek", "source": "mcp"})
        self._line({"v": 1, "ts": iso(start), "op": "state", "id": "d-s", "state": "running"})
        w = cc.wastes(self.logs, now=NOW)
        self.assertEqual(len(w["items"]), 1)
        it = w["items"][0]
        self.assertEqual((it["kind"], it["executor"], it["at"]),
                         ("silent_stop", "deepseek", iso(start)))
        self.assertIn("no update for", it["event"])

    def test_running_with_recent_update_is_not_waste(self):
        start = NOW - timedelta(minutes=5)
        self._line({"v": 1, "ts": iso(start), "op": "create", "id": "d-r", "title": "alive",
                    "agent": "deepseek", "source": "mcp"})
        self._line({"v": 1, "ts": iso(start), "op": "state", "id": "d-r", "state": "running"})
        self._line({"v": 1, "ts": iso(NOW - timedelta(minutes=4)), "op": "step", "id": "d-r",
                    "text": "still working"})
        self.assertEqual(cc.wastes(self.logs, now=NOW)["items"], [])

    def test_torn_line_is_skipped(self):
        with (self.logs / "delegations.jsonl").open("w", encoding="utf-8") as fh:
            fh.write("{this is not json\n")
        self._failed(did="d-ok", summary="permission denied")
        w = cc.wastes(self.logs, now=NOW)
        self.assertEqual(len(w["items"]), 1)
        self.assertEqual((w["items"][0]["kind"], w["items"][0]["task"]),
                         ("permission", "task"))

    def test_empty_logs_yield_no_waste(self):
        w = cc.wastes(self.logs, now=NOW)
        self.assertEqual(w["items"], [])
        self.assertEqual(w["by_kind"]["permission"], [])


class WasteFromDespachos(unittest.TestCase):
    """Queue dispatch outcomes from _despachos.jsonl, read leniently."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.logs = Path(self.tmp.name) / "logs"
        self.logs.mkdir(parents=True)
        self.queue = Path(self.tmp.name) / "queue"
        (self.queue / "tarefas").mkdir(parents=True)  # english-ok: queue directory name
        (self.queue / "respostas").mkdir(parents=True)  # english-ok: queue directory name

    def tearDown(self):
        self.tmp.cleanup()

    def _line(self, rec):
        with (self.queue / "respostas" / "_despachos.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")

    def test_permission_outcome(self):
        self._line({"ts": iso(NOW - timedelta(minutes=20)), "task": "001-x", "executor": "glm",
                    "state": "failed", "error": "permission denied: external_directory"})
        w = cc.wastes(self.logs, self.queue, NOW)
        self.assertEqual(len(w["items"]), 1)
        it = w["items"][0]
        self.assertEqual((it["kind"], it["executor"], it["task"], it["source"]),
                         ("permission", "glm", "001-x", "outcomes"))
        self.assertEqual(it["at"], iso(NOW - timedelta(minutes=20)))

    def test_timeout_outcome(self):
        self._line({"ts": iso(NOW), "task": "002", "executor": "glm", "error": "timeout de 30 min"})
        w = cc.wastes(self.logs, self.queue, NOW)
        self.assertEqual(w["items"][0]["kind"], "timeout")

    def test_quota_outcome(self):
        self._line({"ts": iso(NOW), "task": "003", "executor": "glm",
                    "error": "cota de 5 h esgotada"})  # english-ok: queue error text
        w = cc.wastes(self.logs, self.queue, NOW)
        self.assertEqual(w["items"][0]["kind"], "quota")

    def test_state_only_failure_is_unidentified(self):
        self._line({"ts": iso(NOW), "task": "004", "executor": "glm", "state": "failed"})
        w = cc.wastes(self.logs, self.queue, NOW)
        self.assertEqual(w["items"][0]["kind"], "unidentified")

    def test_success_outcome_is_skipped(self):
        self._line({"ts": iso(NOW), "task": "005", "executor": "glm", "state": "done"})
        self.assertEqual(cc.wastes(self.logs, self.queue, NOW)["items"], [])

    def test_record_without_signal_is_skipped(self):
        self._line({"ts": iso(NOW), "task": "006"})
        self.assertEqual(cc.wastes(self.logs, self.queue, NOW)["items"], [])

    def test_torn_line_is_skipped(self):
        with (self.queue / "respostas" / "_despachos.jsonl").open("w", encoding="utf-8") as fh:
            fh.write("{not json\n")
        self._line({"ts": iso(NOW), "task": "007", "executor": "glm", "error": "timeout"})
        w = cc.wastes(self.logs, self.queue, NOW)
        self.assertEqual(len(w["items"]), 1)
        self.assertEqual(w["items"][0]["task"], "007")


class WasteGrouping(unittest.TestCase):
    """Failures are grouped by cause and newest first, across both sources."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.logs = Path(self.tmp.name) / "logs"
        self.logs.mkdir(parents=True)
        self.queue = Path(self.tmp.name) / "queue"
        (self.queue / "tarefas").mkdir(parents=True)  # english-ok: queue directory name
        (self.queue / "respostas").mkdir(parents=True)  # english-ok: queue directory name

    def tearDown(self):
        self.tmp.cleanup()

    def test_by_kind_and_newest_first(self):
        with (self.logs / "delegations.jsonl").open("a", encoding="utf-8") as fh:
            start = iso(NOW - timedelta(hours=1))
            fh.write(json.dumps({"v": 1, "ts": start, "op": "create", "id": "d-1",
                                 "title": "perm", "agent": "glm", "source": "mcp"}) + "\n")
            fh.write(json.dumps({"v": 1, "ts": start, "op": "state", "id": "d-1",
                                 "state": "running"}) + "\n")
            fh.write(json.dumps({"v": 1, "ts": iso(NOW - timedelta(minutes=10)), "op": "state",
                                 "id": "d-1", "state": "failed",
                                 "summary": "permission denied"}) + "\n")
        with (self.queue / "respostas" / "_despachos.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": iso(NOW - timedelta(minutes=5)), "task": "t-q",
                                 "executor": "deepseek", "error": "quota exhausted"}) + "\n")
        w = cc.wastes(self.logs, self.queue, NOW)
        self.assertEqual(sorted(w["by_kind"]), sorted(cc.WASTE_KINDS))
        self.assertEqual(len(w["by_kind"]["permission"]), 1)
        self.assertEqual(len(w["by_kind"]["quota"]), 1)
        self.assertEqual(len(w["by_kind"]["unidentified"]), 0)
        # newest first: the quota outcome (5 min ago) before the permission failure (10 min ago)
        self.assertEqual([it["kind"] for it in w["items"]], ["quota", "permission"])


class CockpitSnapshot(unittest.TestCase):
    """GET /api/gui/cockpit: one aggregated read that reuses the readers, never re-derives them."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.logs = Path(self.tmp.name) / "logs"
        self.logs.mkdir(parents=True)
        self.queue = Path(self.tmp.name) / "queue"
        (self.queue / "tarefas").mkdir(parents=True)  # english-ok: queue directory name
        (self.queue / "respostas").mkdir(parents=True)  # english-ok: queue directory name

    def tearDown(self):
        self.tmp.cleanup()

    def _store_line(self, rec):
        with (self.logs / "delegations.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")

    def _running_delegation(self, did="d-live", agent="glm", model="glm-5.4"):
        start = iso(NOW - timedelta(minutes=5))
        self._store_line({"v": 1, "ts": start, "op": "create", "id": did, "title": "alive",
                          "agent": agent, "model": model, "source": "mcp"})
        self._store_line({"v": 1, "ts": start, "op": "state", "id": did, "state": "running"})
        self._store_line({"v": 1, "ts": iso(NOW - timedelta(minutes=1)), "op": "step",
                          "id": did, "text": "still working"})

    def _failed_delegation(self, did="d-dead", summary="permission denied"):
        start = iso(NOW - timedelta(hours=1))
        self._store_line({"v": 1, "ts": start, "op": "create", "id": did, "title": "task",
                          "agent": "glm", "source": "mcp"})
        self._store_line({"v": 1, "ts": start, "op": "state", "id": did, "state": "running"})
        self._store_line({"v": 1, "ts": iso(NOW - timedelta(minutes=10)), "op": "state",
                          "id": did, "state": "failed", "summary": summary})

    def _objectives_yml(self):
        # english-ok-begin: the owner's objetivos.yml is written in Portuguese; these are its keys
        yml = """\
planos:
  - id: painel
    titulo: Painel
    meta: Ver tudo no painel
    objetivos:
      - titulo: Objetivo
        tarefas:
          - titulo: Tarefa
            status: a_fazer
"""
        # english-ok-end
        (self.queue / "objetivos.yml").write_text(yml, encoding="utf-8")  # english-ok: owner file name

    def _pacing_payload(self):
        return {"ok": True, "now": iso(NOW),
                "subscriptions": [{"id": "mine", "label": "Mine", "stale": False}],
                "balances": [{"id": "deepseek", "label": "DeepSeek API", "ok": True}],
                "unmetered": [{"id": "cursor", "label": "Cursor"}],
                "sources": [{"name": "file", "stale": False, "stale_reason": None}],
                "zones": {}}

    def _fake_gpu(self, now):
        return {"id": "rtx3090", "label": "RTX 3090", "busy": True, "checked_at": iso(now),
                "stale": False, "stale_reason": None, "utilization_pct": 40.0, "processes": 2}

    def test_snapshot_aggregates_every_reader_and_reuses_pacing_build(self):
        self._running_delegation()
        self._failed_delegation(summary="permission denied reading /root")
        self._objectives_yml()
        with mock.patch.object(ps, "build", return_value=self._pacing_payload()) as build_mock:
            snap = cc.snapshot(self.logs, self.queue, NOW, gpu_reading=self._fake_gpu)
        build_mock.assert_called_once_with(self.queue, NOW)
        self.assertTrue(snap["ok"])
        self.assertEqual(snap["updated_at"], iso(NOW))
        self.assertEqual(snap["quotas"], self._pacing_payload()["subscriptions"])
        self.assertEqual([b["id"] for b in snap["balances"]], ["deepseek"])
        self.assertEqual([p["id"] for p in snap["unmetered"]], ["cursor"])
        self.assertEqual(snap["gpu"]["state"], "busy")
        self.assertEqual(snap["gpu"]["busy"], True)
        self.assertEqual(snap["objectives"]["present"], True)
        self.assertEqual(snap["objectives"]["plans"][0]["id"], "painel")
        self.assertEqual([w["kind"] for w in snap["wastes"]], ["permission"])
        self.assertEqual(snap["wastes_by_kind"]["permission"][0]["task"], "task")
        self.assertEqual([e["executor"] for e in snap["activity"]], ["glm"])
        self.assertEqual(snap["sources"], self._pacing_payload()["sources"])

    def test_snapshot_carries_freshness_and_error_per_source(self):
        # A missing objectives file and a stale GPU must stay visible, not become fake zeros.
        with mock.patch.object(ps, "build", return_value=self._pacing_payload()):
            snap = cc.snapshot(self.logs, self.queue, NOW,
                               gpu_reading=lambda now: {"id": "rtx3090", "label": "RTX 3090",
                                                        "busy": None, "stale": True,
                                                        "stale_reason": "ssh timed out",
                                                        "error": "ssh timed out"})
        self.assertEqual(snap["gpu"]["state"], "unknown")
        self.assertTrue(snap["gpu"]["stale"])
        self.assertEqual(snap["gpu"]["stale_reason"], "ssh timed out")
        self.assertEqual(snap["objectives"]["present"], False)
        self.assertEqual(snap["quotas"][0]["stale"], False)


COPILOT_FAKE_BODY = json.dumps({
    "login": "secret-login",
    "quota_reset_date": "2027-01-01",
    "quota_reset_date_utc": "2027-01-01T00:00:00.000Z",
    "quota_snapshots": {"premium_interactions": {
        "percent_remaining": 20.0, "remaining": 160, "entitlement": 200, "unlimited": False}},
})


class _FakeResp(io.BytesIO):
    """A urllib response built from bytes (read-only), shaped like urlopen's return value."""

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class CockpitWithFakeSources(unittest.TestCase):
    """The cockpit's aggregated read with every reader wired to fake sources — no network.

    gh (Copilot) and the DeepSeek / Z.ai HTTPS calls are intercepted; Codex and Antigravity come
    from synthetic files; the GPU reading is injected. The payload must carry real used/remaining,
    resets, the 80%/100% alerts, per-source freshness and the four waste classes, and it must never
    leak a key, a raw field, or raw service output.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.logs = root / "logs"
        self.logs.mkdir(parents=True)
        self.queue = root / "queue"
        (self.queue / "tarefas").mkdir(parents=True)  # english-ok: queue directory name
        (self.queue / "respostas").mkdir(parents=True)  # english-ok: queue directory name
        self.codex = root / "codex"
        self.secrets = root / "secrets.env"
        self.providers = root / "providers.json"
        self.subs = root / "subs.json"
        os.environ["ORACFIT_SUBSCRIPTIONS"] = str(self.subs)
        os.environ["ORACFIT_SECRETS_FILE"] = str(self.secrets)
        os.environ["ORACFIT_PROVIDERS_FILE"] = str(self.providers)
        os.environ["CODEX_HOME"] = str(self.codex)
        os.environ["XDG_CACHE_HOME"] = str(root / "cache")
        for cache in (ps._sources, ps._history_cache, ps._codex_cache, ps._copilot_cache,
                      ps._balance_cache, ps._quota_cache, ps._gpu_cache):
            cache.clear()
        ps._copilot_good = None
        ps._gpu_good = None
        cc._gpu = cc.GpuActivity()
        self._real_run = subprocess.run

    def tearDown(self):
        for key in ("ORACFIT_SUBSCRIPTIONS", "ORACFIT_SECRETS_FILE", "ORACFIT_PROVIDERS_FILE",
                    "CODEX_HOME", "XDG_CACHE_HOME"):
            os.environ.pop(key, None)
        subprocess.run = self._real_run
        ps._copilot_good = None
        ps._gpu_good = None
        cc._gpu = cc.GpuActivity()
        self.tmp.cleanup()

    # ── synthetic sources ─────────────────────────────────────────────────────

    def _write_providers(self):
        self.providers.write_text(json.dumps({"providers": [
            {"id": "deepseek", "label": "DeepSeek API", "env": "DEEPSEEK_API_KEY", "meter": "balance"},
            {"id": "glm", "label": "GLM", "env": "ZAI_API_KEY", "meter": "quota"},
            {"id": "antigravity", "label": "Antigravity", "meter": "quota"},
            {"id": "codex", "label": "Codex", "meter": "quota"},
            {"id": "cursor", "label": "Cursor", "env": "CURSOR_API_KEY"},
            {"id": "opencode-go", "label": "OpenCode Go", "env": "OPENCODE_GO_API_KEY"},
        ]}))

    def _write_secrets(self):
        self.secrets.write_text(
            "DEEPSEEK_API_KEY=sk-test-123456789012\nZAI_API_KEY=zai-test-123456789\n",
            encoding="utf-8")

    def _write_owner(self):
        self.subs.write_text(json.dumps({"schema_version": "1.0", "updated_at": iso(NOW),
                                         "subscriptions": []}))

    def _write_cota(self):
        # english-ok-begin: the queue's _cota.json keys
        doc = {"cinco_horas_pct": 15, "semanal_pct": 60,
               "renova_5h": iso(NOW + timedelta(hours=3)),
               "renova_semanal": iso(NOW + timedelta(days=5)),
               "atualizado_em": iso(NOW)}
        # english-ok-end
        (self.queue / "respostas" / "_cota.json").write_text(json.dumps(doc))  # english-ok: queue dir

    def _write_codex(self):
        d = self.codex / "sessions" / "2026" / "12" / "21"
        d.mkdir(parents=True, exist_ok=True)
        rl = {"limit_id": "codex",
              "primary": {"used_percent": 85.0, "window_minutes": 300, "resets_at": int((NOW + timedelta(hours=3)).timestamp())},
              "secondary": {"used_percent": 30.0, "window_minutes": 10080, "resets_at": int((NOW + timedelta(days=4)).timestamp())}}
        (d / "rollout-test.jsonl").write_text(
            json.dumps({"timestamp": "2026-12-21T10:00:00Z", "type": "session_meta",
                        "payload": {}}) + "\n" +
            json.dumps({"timestamp": "2026-12-21T12:00:00Z", "type": "event_msg",
                        "payload": {"type": "token_count", "rate_limits": rl}}) + "\n",
            encoding="utf-8")

    def _store_line(self, rec):
        with (self.logs / "delegations.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")

    def _failed(self, did, summary):
        start = iso(NOW - timedelta(hours=1))
        self._store_line({"v": 1, "ts": start, "op": "create", "id": did, "title": "task",
                          "agent": "glm", "source": "mcp"})
        self._store_line({"v": 1, "ts": start, "op": "state", "id": did, "state": "running"})
        self._store_line({"v": 1, "ts": iso(NOW - timedelta(minutes=10)), "op": "state",
                          "id": did, "state": "failed", "summary": summary})

    def _write_delegations(self):
        self._failed("d-perm", "permission denied reading /root")
        self._failed("d-timeout", "stopped after 10800 s")
        self._failed("d-quota", "quota exhausted for the window")
        silent = iso(NOW - timedelta(hours=13))
        self._store_line({"v": 1, "ts": silent, "op": "create", "id": "d-silent",
                          "title": "stuck", "agent": "deepseek", "source": "mcp"})
        self._store_line({"v": 1, "ts": silent, "op": "state", "id": "d-silent",
                          "state": "running"})
        live = iso(NOW - timedelta(minutes=5))
        self._store_line({"v": 1, "ts": live, "op": "create", "id": "d-live", "title": "alive",
                          "agent": "opencode", "source": "mcp"})
        self._store_line({"v": 1, "ts": live, "op": "state", "id": "d-live", "state": "running"})
        self._store_line({"v": 1, "ts": iso(NOW - timedelta(minutes=1)), "op": "step",
                          "id": "d-live", "text": "still working"})

    def _write_objectives(self):
        # english-ok-begin: the owner's objetivos.yml is written in Portuguese; these are its keys
        yml = """\
planos:
  - id: painel
    titulo: Painel
    meta: Ver tudo no painel
    objetivos:
      - titulo: Objetivo
        tarefas:
          - titulo: Tarefa
            status: a_fazer
"""
        # english-ok-end
        (self.queue / "objetivos.yml").write_text(yml, encoding="utf-8")  # english-ok: owner file

    # ── fake network (gh / DeepSeek / Z.ai) ───────────────────────────────────

    def _fake_run(self, argv, *a, **k):
        if isinstance(argv, (list, tuple)) and argv and argv[0] == "gh":
            return subprocess.CompletedProcess(argv, 0, COPILOT_FAKE_BODY, "")
        return self._real_run(argv, *a, **k)

    def _fake_run_fail(self, argv, *a, **k):
        if isinstance(argv, (list, tuple)) and argv and argv[0] == "gh":
            return subprocess.CompletedProcess(argv, 1, "", "")
        return self._real_run(argv, *a, **k)

    def _fake_urlopen(self, req, timeout=0):
        url = req.full_url
        if url == "https://api.deepseek.com/user/balance":
            return _FakeResp(json.dumps({"is_available": True, "balance_infos": [
                {"currency": "USD", "total_balance": "10.00", "granted_balance": "0.00",
                 "topped_up_balance": "10.00"}]}).encode())
        if url == ps.GLM_QUOTA_URL:
            reset5 = int((NOW + timedelta(hours=3)).timestamp() * 1000)
            resetw = int((NOW + timedelta(days=5)).timestamp() * 1000)
            return _FakeResp(json.dumps({"code": 200, "data": {"limits": [
                {"type": "TOKENS_LIMIT", "unit": 3, "number": 5, "percentage": 100,
                 "nextResetTime": reset5},
                {"type": "TOKENS_LIMIT", "unit": 6, "number": 1, "percentage": 30,
                 "nextResetTime": resetw}]}}).encode())
        raise urllib.error.URLError("unexpected url: " + url)

    @staticmethod
    def _fail_urlopen(req, timeout=0):
        raise urllib.error.URLError("no network")

    @staticmethod
    def _gpu_idle(now):
        return {"id": "rtx3090", "label": "RTX 3090", "busy": False, "stale": False,
                "checked_at": iso(now), "utilization_pct": 0.0, "processes": 0}

    def test_aggregate_with_fake_sources_and_no_leak(self):
        self._write_providers()
        self._write_secrets()
        self._write_owner()
        self._write_cota()
        self._write_codex()
        self._write_delegations()
        self._write_objectives()
        with mock.patch.object(subprocess, "run", side_effect=self._fake_run), \
                mock.patch.object(urllib.request, "urlopen", side_effect=self._fake_urlopen):
            snap = cc.snapshot(self.logs, self.queue, NOW, gpu_reading=self._gpu_idle)

        quotas = {s["id"]: s for s in snap["quotas"]}
        # Copilot: 20 % remaining -> 80 % used -> warning, monthly reset.
        cop = quotas["copilot"]["windows"][0]
        self.assertEqual((cop["used"], cop["used_pct"], cop["remaining_pct"], cop["alert"]),
                         (80.0, 0.8, 0.2, "warning"))
        self.assertEqual(cop["reset_at"], "2027-01-01T00:00:00Z")
        self.assertFalse(quotas["copilot"]["stale"])
        # GLM: the 5h window is 100 % used -> exhausted; the weekly one is 30 % used, no alert.
        glm = {w["window_id"]: w for w in quotas["glm"]["windows"]}
        self.assertEqual((glm["short_5h"]["used"], glm["short_5h"]["used_pct"],
                          glm["short_5h"]["remaining_pct"], glm["short_5h"]["alert"]),
                         (100.0, 1.0, 0.0, "exhausted"))
        self.assertEqual((glm["weekly"]["used"], glm["weekly"]["alert"]), (30.0, None))
        # Codex: primary 85 % used -> warning.
        codex = {w["window_id"]: w for w in quotas["codex"]["windows"]}
        self.assertEqual((codex["short_5h"]["used"], codex["short_5h"]["alert"]), (85.0, "warning"))
        self.assertFalse(quotas["codex"]["stale"])
        # Antigravity: 15 % left -> 85 % used (warning); 60 % left -> 40 % used.
        ag = {w["window_id"]: w for w in quotas["antigravity-omarchy"]["windows"]}
        self.assertEqual((ag["short_5h"]["used"], ag["short_5h"]["alert"]), (85.0, "warning"))
        self.assertEqual(ag["weekly"]["used"], 40.0)
        # Balance, no-meter plans, GPU, waste classes, activity and objectives.
        self.assertEqual((snap["balances"][0]["total"], snap["balances"][0]["currency"]),
                         ("10.00", "USD"))
        unmetered = {p["id"] for p in snap["unmetered"]}
        self.assertTrue({"cursor", "opencode-go"} <= unmetered)
        self.assertFalse(unmetered & {"deepseek", "glm", "codex", "antigravity"})
        self.assertEqual(snap["gpu"]["state"], "idle")
        self.assertTrue({"permission", "timeout", "quota", "silent_stop"} <=
                        {w["kind"] for w in snap["wastes"]})
        states = {e["id"]: e["state"] for e in snap["activity"]}
        self.assertEqual(states.get("d-live"), "running")
        self.assertEqual(states.get("d-silent"), "unknown")
        self.assertTrue(snap["objectives"]["present"])

        # No key or raw field reaches the response, and no key reaches the local sample file.
        blob = json.dumps(snap)
        for secret in ("sk-test-123456789012", "zai-test-123456789", "secret-login",
                       "quota_snapshots", "premium_interactions", "balance_infos",
                       "percent_remaining", "used_percent"):
            self.assertNotIn(secret, blob)
        self.assertNotIn("zai-test", ps.samples_path().read_text(encoding="utf-8"))

    def test_stale_and_error_surfaces_not_fake_zeros(self):
        self._write_providers()
        self._write_secrets()
        # No owner file, no _cota.json, no Codex sessions; gh and the HTTPS calls all fail.
        with mock.patch.object(subprocess, "run", side_effect=self._fake_run_fail), \
                mock.patch.object(urllib.request, "urlopen", side_effect=self._fail_urlopen):
            snap = cc.snapshot(self.logs, self.queue, NOW,
                               gpu_reading=lambda now: {"id": "rtx3090", "label": "RTX 3090",
                                                        "busy": None, "stale": True,
                                                        "checked_at": iso(now),
                                                        "stale_reason": "ssh timed out"})
        self.assertEqual(snap["quotas"], [])
        self.assertEqual(len(snap["balances"]), 1)
        self.assertFalse(snap["balances"][0]["ok"])
        self.assertIn("error", snap["balances"][0])
        self.assertEqual(snap["gpu"]["state"], "unknown")
        self.assertTrue(snap["gpu"]["stale"])
        self.assertEqual(snap["gpu"]["stale_reason"], "ssh timed out")
        self.assertTrue(snap["sources"][0]["stale"])



class ExecutorRows(unittest.TestCase):
    """One row per executor joins quota, burn rate, dry-out, reset, model and running tasks."""

    SPECS = [
        {"id": "glm", "label": "GLM", "model": "glm-5.4", "quota": "glm", "match": ["glm"]},
        {"id": "deepseek", "label": "DeepSeek API", "model": "deepseek-flash", "balance": "deepseek",
         "match": ["deepseek", "dsh"]},
        {"id": "antigravity", "label": "Antigravity", "model": "gemini", "quota": "antigravity-",
         "match": ["antigravity"]},
        {"id": "copilot", "label": "Copilot", "model": "auto", "quota": "copilot", "match": ["copilot"]},
        {"id": "opencode-go", "label": "OpenCode Go", "model": "x", "unmetered": "opencode-go", "match": ["go"]},
        {"id": "rtx3090", "label": "RTX 3090", "gpu": True, "match": ["3090"]},
    ]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_CACHE_HOME": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def snap(self, total="12.00"):
        return {
            "quotas": [{"id": "glm", "label": "GLM", "governing_window": "short_5h", "zone": "red",
                        "exhausted": False, "updated_at": iso(NOW), "windows": [
                            {"window_id": "short_5h", "label": "Janela 5h", "limit": 100, "used_pct": 0.6,  # english-ok: UI label
                             "v_now": 20.0, "eta_hours": 1.5, "reset_at": iso(NOW + timedelta(hours=3)),
                             "dry_before_reset": True, "estimated_rate": True},
                            {"window_id": "weekly", "label": "Semanal", "limit": 100, "used_pct": 0.3,  # english-ok: UI label
                             "v_now": None, "eta_hours": None, "reset_at": iso(NOW + timedelta(days=4))}]},
                       {"id": "antigravity-beelink", "label": "Antigravity (beelink)", "windows": []},
                       {"id": "antigravity-omarchy", "label": "Antigravity (omarchy)", "windows": []}],
            "balances": [{"id": "deepseek", "ok": True, "total": total, "currency": "USD",
                          "available": True, "checked_at": iso(NOW)}],
            "unmetered": [{"id": "opencode-go", "quota": "plano mensal"}],  # english-ok: UI text
            "activity": [{"executor": "glm@beelink", "model": "glm-5.4", "title": "fix cockpit",
                          "state": "running", "duration_seconds": 60}],
            "gpu": {"state": "idle", "checked_at": iso(NOW)},
        }

    def use(self, used, minutes, tasks=0, zone="blue", reset=None):
        snap = self.snap()
        sub = snap["quotas"][0]
        sub["zone"], sub["windows"] = zone, [{"window_id": "weekly", "label": "W", "limit": 100, "used_pct": used,
                                              "v_now": 0.0, "reset_at": reset or iso(NOW + timedelta(days=4))}]
        snap["activity"] = [{"executor": "glm@beelink", "title": "t", "state": "running",
                             "duration_seconds": tasks * 60}] if tasks else []
        return self.rows(snap, NOW + timedelta(minutes=minutes))["glm:glm"]

    def test_last_use_moves_only_when_the_meter_moves(self):
        self.assertIsNone(self.use(0.30, 0)["last_use_at"])
        self.assertEqual(self.use(0.31, 10)["last_use_at"], iso(NOW + timedelta(minutes=10)))
        self.assertEqual(self.use(0.31, 20)["last_use_at"], iso(NOW + timedelta(minutes=10)))

    def test_running_without_consumption_is_stuck_and_idle_with_slack_warns(self):
        self.use(0.30, 0); self.use(0.31, 10)
        self.assertIsNone(self.use(0.31, 39, tasks=60)["use_alert"])
        self.assertEqual(self.use(0.31, 41, tasks=60)["use_alert"], {"kind": "stuck", "quiet_seconds": 1860})
        self.assertIsNone(self.use(0.31, 42, tasks=5)["use_alert"])  # the task just started
        self.assertEqual(self.use(0.31, 43)["use_alert"]["kind"], "idle")
        self.assertIsNone(self.use(0.31, 44, zone="red")["use_alert"])  # stopped on purpose: braking
        self.assertIsNone(self.use(0.32, 45, tasks=60)["use_alert"])

    def test_reset_is_not_consumption(self):
        self.use(0.30, 0)
        self.assertIsNone(self.use(0.40, 5, reset=iso(NOW + timedelta(days=11)))["last_use_at"])

    def rows(self, snap, now=NOW):
        return {r["id"] + ":" + str(r.get("source_id") or ""): r for r in cc.executors(snap, now, self.SPECS)}

    def test_quota_row_has_model_pct_burn_dry_out_reset_and_task(self):
        r = self.rows(self.snap())["glm:glm"]
        self.assertEqual(r["model"], "glm-5.4")
        self.assertEqual(r["used_pct"], 60.0)
        self.assertEqual(r["burn_pct_per_hour"], 20.0)
        self.assertEqual(r["eta_at"], iso(NOW + timedelta(hours=1.5)))
        self.assertEqual(r["reset_at"], iso(NOW + timedelta(hours=3)))
        self.assertTrue(r["dry_before_reset"])
        self.assertEqual(r["running_count"], 1)
        self.assertEqual(r["running"][0]["title"], "fix cockpit")
        self.assertEqual(len(r["windows"]), 2)
        self.assertEqual(r["advice"], "brake_now")  # red zone: it runs dry before the reset

    def test_advice_follows_the_zone(self):
        snap = self.snap()
        snap["quotas"][0]["zone"] = "blue"
        # the short window still runs dry before its reset: that wins over a zone counted with extra resets
        self.assertEqual(self.rows(snap)["glm:glm"]["advice"], "brake_now")
        snap["quotas"][0]["windows"][0]["v_now"] = 5.0
        self.assertEqual(self.rows(snap)["glm:glm"]["advice"], "accelerate")
        snap["quotas"][0]["exhausted"] = True
        self.assertEqual(self.rows(snap)["glm:glm"]["advice"], "wait_reset")

    def test_prefix_quota_gives_one_row_per_machine(self):
        rows = self.rows(self.snap())
        self.assertIn("antigravity:antigravity-beelink", rows)
        self.assertIn("antigravity:antigravity-omarchy", rows)
        self.assertEqual(rows["antigravity:antigravity-omarchy"]["label"], "Antigravity (omarchy)")

    def test_missing_quota_is_no_reading_not_zero(self):
        r = self.rows(self.snap())["copilot:"]
        self.assertTrue(r["no_reading"])
        self.assertNotIn("used_pct", r)

    def test_balance_spend_rate_from_samples_and_reset_by_top_up(self):
        self.rows(self.snap("12.00"), NOW)
        r = self.rows(self.snap("11.00"), NOW + timedelta(hours=2))["deepseek:"]
        self.assertEqual(r["balance"], 11.0)
        self.assertAlmostEqual(r["spend_per_hour"], 0.5)
        self.assertEqual(r["eta_at"], iso(NOW + timedelta(hours=2 + 22)))
        topped = self.rows(self.snap("21.00"), NOW + timedelta(hours=3))["deepseek:"]
        self.assertIsNone(topped["spend_per_hour"])  # a top-up starts a fresh measurement

    def test_extra_resets_refill_the_window(self):
        import lib_pacing as lp
        sub = {"id": "glm", "policy": "PACE_TO_RESET", "reserve_pct": 0.05, "windows": [
            {"window_id": "weekly", "label": "Semanal", "limit": 100, "used": 43, "burn_rate_1h": 2.0,  # english-ok: UI label
             "reset_at": iso(NOW + timedelta(hours=125)), "extra_resets": 3}]}
        m = lp.subscription_metrics(sub, NOW)
        w = m["windows"][0]
        self.assertEqual(w["extra_resets"], 3)
        self.assertFalse(w["dry_before_reset"])  # 352 points left at 2/h last past the reset
        self.assertNotIn(m["zone"], ("red",))
        sub["windows"][0]["extra_resets"] = 0
        self.assertTrue(lp.subscription_metrics(sub, NOW)["windows"][0]["dry_before_reset"])

    def test_exhausted_with_extra_reset_says_use_it(self):
        snap = self.snap()
        snap["quotas"][0]["exhausted"] = True
        snap["quotas"][0]["windows"][1]["exhausted"] = True
        snap["quotas"][0]["windows"][1]["extra_resets"] = 2
        self.assertEqual(self.rows(snap)["glm:glm"]["advice"], "use_extra_reset")

    def test_extras_file(self):
        f = Path(self.tmp.name) / "extras.json"
        f.write_text('{"glm": {"extra_resets": 3}}', encoding="utf-8")
        with mock.patch.dict(os.environ, {"ORACFIT_QUOTA_EXTRAS": str(f)}):
            self.assertEqual(ps.extra_resets("glm"), 3)
            self.assertEqual(ps.extra_resets("codex"), 0)
        with mock.patch.dict(os.environ, {"ORACFIT_QUOTA_EXTRAS": str(f) + ".missing"}):
            self.assertEqual(ps.extra_resets("glm"), 0)

    def test_unmetered_and_gpu_rows(self):
        rows = self.rows(self.snap())
        self.assertEqual(rows["opencode-go:"]["kind"], "unmetered")
        self.assertEqual(rows["opencode-go:"]["plan"], "plano mensal")  # english-ok: UI text
        self.assertEqual(rows["rtx3090:"]["state"], "idle")

    def test_task_matching_does_not_cross_executors(self):
        snap = self.snap()
        snap["activity"] = [{"executor": "goose", "title": "x"}, {"executor": "DeepSeek Harness", "title": "y"}]
        rows = self.rows(snap)
        self.assertEqual(rows["opencode-go:"]["running_count"], 0)
        self.assertEqual(rows["deepseek:"]["running_count"], 1)

    def test_broken_specs_file_is_empty_not_a_crash(self):
        bad = Path(self.tmp.name) / "executors.json"
        bad.write_text("{not json", encoding="utf-8")
        self.assertEqual(cc.executor_specs(bad), [])

    def test_shipped_specs_file_parses(self):
        ids = [s["id"] for s in cc.executor_specs()]
        self.assertIn("glm", ids)
        self.assertIn("deepseek", ids)


class QueueExecutorHeader(unittest.TestCase):
    """A queue task names its executor in the header; the title is the first body line, not the header."""

    def test_executor_and_time_headers(self):
        import lib_delegations as dl
        with tempfile.TemporaryDirectory() as tmp:
            q = Path(tmp)
            # english-ok-begin: the queue's own directory and header names
            (q / "tarefas").mkdir()
            (q / "respostas").mkdir()
            (q / "tarefas" / "001-a.md").write_text(
                "pasta: ~/x\nexecutor: glm\ntempo: 45m\nFix the cockpit rows\n", encoding="utf-8")
            (q / "tarefas" / "002-b.md").write_text("pasta: ~/x\nPlain task\n", encoding="utf-8")
            (q / "tarefas" / "003-cauda-longa.md").write_text(
                "pasta: ~/x\nexecutor: go\nlibera: ~/y\nResponda em pt-BR, curto.\nDo it\n", encoding="utf-8")
            # english-ok-end
            items = {i["task"]: i for i in dl.read_agy_queue(q, "beelink")}
        self.assertEqual(items["001-a"]["title"], "Fix the cockpit rows")
        self.assertEqual(items["001-a"]["agent"], "glm@beelink")
        self.assertEqual(items["001-a"]["model"], "glm-5.3-flash")
        self.assertEqual(items["002-b"]["agent"], "antigravity@beelink")
        self.assertEqual(items["002-b"]["model"], dl.AGY_DEFAULT_MODEL)
        self.assertEqual(items["003-cauda-longa"]["title"], "003 · cauda longa")  # english-ok: queue file name
        self.assertEqual(items["003-cauda-longa"]["agent"], "go@beelink")

if __name__ == "__main__":
    unittest.main(verbosity=1)
