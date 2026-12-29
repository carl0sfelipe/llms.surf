#!/usr/bin/env python3
# english-ok-begin: the backlog fixture below must carry the Portuguese status words the parser reads
"""Proof: bin/oracfit-todo-server.py shows a backlog item that says "not done" as delivered.

_norm_backlog_state() looks for the substrings of "done" (feito / fechado / done / conclu / entregue /
closed) before anything else, so a Estado cell that negates them — "não concluído", "não feito",
"not done" — turns into the hint "feito". For an item without a ring in the ledger the hint is the
status: /api/gui/todo marks it feito, strikes it through on /todo.html, counts it in counters.feito
and the page can announce that everything was delivered while the work was never done.
Expected: an item the backlog marks as not done is not reported as feito.
Exits 1 printing one 'BUG SHOWN: expected ..., got ...' line when the bug reproduces, 0 when fixed.
"""
import importlib.util
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "bin" / "oracfit-todo-server.py"

BACKLOG = """# Backlog

| Anel | Escopo | Estado |
|---|---|---|
| R-1 | Foundation | feito |
| R-2 | First pillar | não concluído |
| R-3 | Second pillar | not done |
| R-4 | Third pillar | pendente |
"""

NOT_DONE = {"R-2", "R-3"}


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="todo-negated-") as tmp_s:
        target = Path(tmp_s) / "project"
        (target / "docs").mkdir(parents=True)
        (target / "docs" / "BACKLOG.md").write_text(BACKLOG, encoding="utf-8")

        spec = importlib.util.spec_from_file_location("oracfit_todo_server_proof", SERVER)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        payload = mod.todo_payload(target)

        status = {item["id"]: item["status"] for item in payload["items"]}
        wrong = sorted(rid for rid in NOT_DONE if status.get(rid) == "feito")
        if not wrong and status.get("R-1") == "feito":
            print(f"OK: backlog items marked as not done are not reported as done (status {status})")
            return 0
        print(
            "BUG SHOWN: expected backlog items marked as not done to be reported with a status other "
            f"than done, got them as done: {wrong} (counters {payload['counters']})"
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
# english-ok-end
