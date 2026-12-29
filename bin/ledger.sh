#!/bin/bash
# ledger.sh — Consulta o ledger permanente de dispatches
# Uso: bash bin/ledger.sh [task_name]
# Sem args: tabela resumo (mais recente primeiro)
# Com task_name: registro completo + comando para voltar na sessao

set -euo pipefail

# LEDGER_FILE overrides the path (tests and other checkouts), like bin/dispatch-report.sh.
LEDGER_FILE="${LEDGER_FILE:-$(cd "$(dirname "$0")/.." && pwd)/ledger/ledger.jsonl}"

if [ ! -f "$LEDGER_FILE" ] || [ ! -s "$LEDGER_FILE" ]; then
  echo "Ledger vazio — nenhum dispatch registrado ainda."
  exit 0
fi

if [ $# -eq 0 ]; then
  python3 -c '
import json, sys


def is_dispatch(row):
    """The rings append their `ring-v1` events to this file. Only a row
    with a task is a dispatch."""
    return bool(row.get("task_name")) and "schema" not in row


records = []
with open(sys.argv[1]) as f:
    for line in f:
        line = line.strip()
        if line:
            row = json.loads(line)
            if is_dispatch(row):
                records.append(row)

records.reverse()

hdr = "{:<25} {:<30} {:<10} {:<10} {:<10} {:<10} {:<38}".format(
    "TASK", "MODEL", "DURACAO", "TOK_IN", "TOK_OUT", "CUSTO", "SESSION_ID")
sep = "-" * len(hdr)
print(hdr)
print(sep)

for r in records:
    task = r["task_name"][:24]
    model = (r["model"].get("id", "") or "")[:29]
    dur = str(r["duration_seconds"]) + "s"
    # null means "no source measured it". Rows written before that rule carry
    # 0 for the same thing, so a zero price reads as unknown too.
    tin = r.get("tokens_input")
    tout = r.get("tokens_output")
    cost = r.get("cost_usd")
    tin = "-" if tin is None else tin
    tout = "-" if tout is None else tout
    cost = "${:.4f}".format(cost) if type(cost) in (int, float) and cost > 0 else "unknown"
    sid = r["session_id"][:37] if r["session_id"] else "-"
    print("{:<25} {:<30} {:<10} {:<10} {:<10} {:<10} {:<38}".format(
        task, model, dur, tin, tout, cost, sid))
' "$LEDGER_FILE"
else
  TASK_NAME="$1"
  python3 -c '
import json, sys

task_name = sys.argv[2]


def is_dispatch(row):
    """The rings append their `ring-v1` events to this file. Only a row
    with a task is a dispatch."""
    return bool(row.get("task_name")) and "schema" not in row


with open(sys.argv[1]) as f:
    records = [r for l in f if l.strip() for r in (json.loads(l),) if is_dispatch(r)]
    records.reverse()
    for r in records:
        if r["task_name"] == task_name:
            print(json.dumps(r, indent=2, ensure_ascii=False))
            sid = r.get("session_id", "")
            if sid:
                print(f"\nPara voltar nessa sessao: opencode -s {sid}")
            sys.exit(0)
    print(f"Task nao encontrada: {task_name}")
    sys.exit(1)
' "$LEDGER_FILE" "$TASK_NAME"
fi
