#!/bin/bash
# ledger-finalize.sh — Finalizador de ledger para dispatches background
# Uso: nohup bash bin/ledger-finalize.sh <task_name> &
# Chamado automaticamente por dispatch.sh. Nao executar manualmente.
#
# Required env: LOG_DIR, PID_DIR
# Optional env: DB_PATH (session store of the active CLI; when unset, the
#   finalizer still closes the ledger from the run log), DISPATCH_RUNNER_NAME
#   (RF-07 — CLI name, written as "runner" on the ledger row), DISPATCH_LOCK_FILE
#   (removed at the end, see RNF-07 in bin/dispatch.sh)

set -euo pipefail

DB_PATH="${DB_PATH:-}"
: "${LOG_DIR:?Erro: env LOG_DIR não definida.}"
: "${PID_DIR:?Erro: env PID_DIR não definida.}"

TASK_NAME="${1:?Uso: ledger-finalize.sh <task_name>}"
META_FILE="$PID_DIR/dispatch-${TASK_NAME}.meta"
PID_FILE="$PID_DIR/dispatch-${TASK_NAME}.pid"
LOG_FILE="$LOG_DIR/dispatch-${TASK_NAME}.log"
# LEDGER_DIR sobrejável só para teste (sandbox do D5); default = repo/ledger.
LEDGER_DIR="${LEDGER_DIR:-$(cd "$(dirname "$0")/.." && pwd)/ledger}"
LEDGER_FILE="$LEDGER_DIR/ledger.jsonl"

[ -f "$META_FILE" ] || exit 0
source "$META_FILE"

if [ -f "$PID_FILE" ]; then
  PID=$(cat "$PID_FILE" 2>/dev/null || echo "")
  if [ -n "$PID" ]; then
    while kill -0 "$PID" 2>/dev/null; do
      sleep 3
    done
  fi
fi

# runner_exit — exit code REAL do runner, não "log não vazio" (esse proxy
# registrou "ok" para o dispatch d-07, que alucinou e não fez nada — ver
# plan_dispatch_2.0_fixed.md). dispatch.sh escreve este arquivo depois que o
# runner termina; se o watchdog matou o grupo antes, o arquivo nunca aparece.
EXIT_FILE="$PID_DIR/dispatch-${TASK_NAME}.exit"
if [ -f "$EXIT_FILE" ]; then
  RUNNER_EXIT=$(cat "$EXIT_FILE" 2>/dev/null || echo "")
  [ -n "$RUNNER_EXIT" ] || RUNNER_EXIT="unknown"
else
  RUNNER_EXIT="killed"
fi

# oracle_exit — resultado do comando declarado na seção ## Oráculo do spec,
# rodado DEPOIS que o runner terminou. Sem isto, "modelo despachado" e "modelo
# que resolveu" são a mesma linha no ledger; com isto, viram duas.
BIN_DIR="$(cd "$(dirname "$0")" && pwd)"
ORACULO_CMD=""
ORACULO_EXPECT="0"
# english-ok-begin: spec headings are accepted in Portuguese and in English
if [ -f "$SPEC_FILE" ] && grep -qiE '^#{1,6}[[:space:]]*(or(a|á)culo|oracle)' "$SPEC_FILE"; then
  ORACULO_CMD=$(grep -iE '^[-*][[:space:]]*(comando|command):' "$SPEC_FILE" | head -1 | sed -E 's/^[-*][[:space:]]*(comando|command):[[:space:]]*//I' | sed -E 's/^`(.*)`$/\1/' || true)
  LINHA_EXPECT=$(grep -iE '^[-*][[:space:]]*(exit esperado|expected exit):' "$SPEC_FILE" | head -1 || true)  # optional line: no match must not end this script
# english-ok-end
  if [ -n "$LINHA_EXPECT" ]; then
    ORACULO_EXPECT=$(echo "$LINHA_EXPECT" | grep -oE '[0-9]+' | head -1 || true)
    [ -n "$ORACULO_EXPECT" ] || ORACULO_EXPECT="0"
  fi
fi

if [ -n "$ORACULO_CMD" ]; then
  # set +e: o comando do oráculo pode legitimamente sair não-zero (ex.:
  # check-dup-kit.sh reporta duplicata pendente) — isso é DADO, não erro do
  # script. set -e mataria o finalizador no primeiro oráculo "esperado falhar".
  set +e
  bash "$BIN_DIR/run-check.sh" --quiet bash -c "$ORACULO_CMD" >/dev/null 2>&1
  ORACLE_EXIT=$?
  set -e
  if [ "$ORACLE_EXIT" = "$ORACULO_EXPECT" ]; then
    ORACLE_STATUS="passou"
  else
    ORACLE_STATUS="falhou"
  fi
else
  ORACLE_EXIT="null"
  ORACLE_STATUS="sem-oraculo"
fi

# EXIT_STATUS mantido só por compatibilidade com leitores antigos do ledger;
# runner_exit e oracle_exit são os campos que decidem algo de verdade agora.
EXIT_STATUS="ok"
if [ ! -f "$LOG_FILE" ] || [ ! -s "$LOG_FILE" ]; then
  EXIT_STATUS="unknown"
fi

SESSION_ID=""
FORKS=""
TOKENS_INPUT=0; TOKENS_OUTPUT=0; TOKENS_REASONING=0
TOKENS_CACHE_READ=0; TOKENS_CACHE_WRITE=0
COST_USD=0; MODEL_ID=""; PROVIDER_ID=""

if [ -f "$DB_PATH" ]; then
  # The database is shared by every run on the machine: the log of this run names its own session.
  # The time search is only for a log without events, where a parallel run could be mistaken for this one.
  SESSION_ID=$(grep -oE '"sessionID": ?"ses_[A-Za-z0-9]+"' "$LOG_FILE" 2>/dev/null | tail -1 | grep -oE 'ses_[A-Za-z0-9]+' || true)
  # Prefer a session of the dispatched model; a registry alias may match none, then take the oldest.
  [ -n "$SESSION_ID" ] || SESSION_ID=$(sqlite3 "file:${DB_PATH}?mode=ro" "
    SELECT id FROM session
    WHERE time_created >= $((STARTED_AT * 1000))
    ORDER BY '/${MODEL//\'/}' LIKE '%/' || json_extract(model,'$.id') DESC, time_created ASC LIMIT 1;
  " 2>/dev/null || true)

  if [ -n "$SESSION_ID" ]; then
    IFS='|' read -r TOKENS_INPUT TOKENS_OUTPUT TOKENS_REASONING \
      TOKENS_CACHE_READ TOKENS_CACHE_WRITE COST_USD MODEL_ID PROVIDER_ID < <(
      sqlite3 "file:${DB_PATH}?mode=ro" "
        SELECT tokens_input, tokens_output, tokens_reasoning,
               tokens_cache_read, tokens_cache_write,
               cost, json_extract(model,'$.id'), json_extract(model,'$.providerID')
        FROM session WHERE id = '$SESSION_ID';
      " 2>/dev/null || echo "0|0|0|0|0|0||"
    )

    FORKS=$(sqlite3 "file:${DB_PATH}?mode=ro" "
      SELECT id FROM session WHERE parent_id = '$SESSION_ID' ORDER BY time_created ASC;
    " 2>/dev/null || true)
  fi
fi

# When the session store did not yield a session for this run, read the facts
# the CLI already wrote into the run log (stream event `result`). Invalid
# output from the reader must not abort the finalizer: keep the empty/zero
# values from above. cost_usd stays 0 — the stream does not report a price.
if [ -z "$SESSION_ID" ]; then
  _facts_row=$(
    python3 "$BIN_DIR/lib-oracfit-session-facts.py" "$LOG_FILE" 2>/dev/null \
      | python3 -c '
import json, sys
try:
    obj = json.loads(sys.stdin.read() or "null")
except Exception:
    sys.exit(1)
if not isinstance(obj, dict):
    sys.exit(1)
sid = obj.get("session_id", "")
if not isinstance(sid, str):
    sys.exit(1)

def n(key):
    value = obj.get(key, 0)
    return value if type(value) is int else 0

print("%s|%d|%d|%d|%d" % (
    sid.replace("|", ""),
    n("tokens_input"),
    n("tokens_output"),
    n("tokens_cache_read"),
    n("tokens_cache_write"),
))
' 2>/dev/null || true
  )
  if [ -n "${_facts_row:-}" ]; then
    IFS='|' read -r SESSION_ID TOKENS_INPUT TOKENS_OUTPUT TOKENS_CACHE_READ TOKENS_CACHE_WRITE <<EOF
${_facts_row}
EOF
  fi
  unset _facts_row
fi

FINISHED_AT=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
STARTED_AT_ISO=$(date -u -r "$STARTED_AT" +"%Y-%m-%dT%H:%M:%SZ" 2>/dev/null || date -u -d "@$STARTED_AT" +"%Y-%m-%dT%H:%M:%SZ" 2>/dev/null || echo "$FINISHED_AT")
DURATION=$(( $(date +%s) - STARTED_AT ))
LOG_LINES=$(wc -l < "$LOG_FILE" 2>/dev/null || echo 0)
LOG_LINES=$((LOG_LINES))

# provider_efetivo (E5-M6/R4/D5) — quem REALMENTE serviu o run, gravado pela
# cadeia RF-08 (run-with-fallback) no sucesso. tier:* SEMPRE passa por ela;
# dispatch direto sem cadeia não tem arquivo e fica fora do escopo da
# allowlist. Linha autossuficiente (R5): o run não re-resolve id no registry.
EFETIVO_FILE="$PID_DIR/dispatch-${TASK_NAME}.efetivo"
KERNEL_FILE="${EFETIVO_FILE%.efetivo}.kernel"
# Veredito da allowlist + sidecar do kernel: implementação única, compartilhada com os modos
# (bin/lib-oracfit-allowlist.sh). O .kernel mora ao lado do .efetivo.
# shellcheck source=lib-oracfit-allowlist.sh
source "$BIN_DIR/lib-oracfit-allowlist.sh"
oracfit_free_path_read "$EFETIVO_FILE"
if [ "$ALLOWLIST_STATUS" = "violado" ]; then
  echo "⛔ allowlist violada: provider_efetivo=$PROVIDER_EFETIVO ref=$REF_EFETIVO (data/free-provider-allowlist.json)" >> "$LOG_FILE" 2>/dev/null || true
fi

[ -z "$MODEL_ID" ] && MODEL_ID="$MODEL"

mkdir -p "$LEDGER_DIR"

export TASK_NAME SPEC_FILE MODEL_ID PROVIDER_ID SESSION_ID
export STARTED_AT_ISO FINISHED_AT DURATION EXIT_STATUS
export TOKENS_INPUT TOKENS_OUTPUT TOKENS_REASONING TOKENS_CACHE_READ TOKENS_CACHE_WRITE COST_USD LOG_LINES LOG_FILE LEDGER_FILE FORKS
export RUNNER_NAME="${DISPATCH_RUNNER_NAME:-}"
export RUNNER_EXIT ORACLE_EXIT ORACLE_EXPECT="$ORACULO_EXPECT" ORACLE_STATUS ORACLE_CMD="$ORACULO_CMD"
export REF_EFETIVO PROVIDER_EFETIVO ALLOWLIST_STATUS KERNEL_SHADOW_DIFF
export POLICY_VERSION_CRATE POLICY_VERSION_SHA

python3 -c '
import json, os

forks_raw = os.environ.get("FORKS", "")
session_ids_forks = [f for f in forks_raw.split("\n") if f]

record = {
    "task_name": os.environ["TASK_NAME"],
    "spec_file": os.environ["SPEC_FILE"],
    "model": {
        "id": os.environ.get("MODEL_ID", ""),
        "providerID": os.environ.get("PROVIDER_ID", "")
    },
    "session_id": os.environ.get("SESSION_ID", ""),
    "session_ids_forks": session_ids_forks,
    "started_at": os.environ["STARTED_AT_ISO"],
    "finished_at": os.environ["FINISHED_AT"],
    "duration_seconds": int(os.environ["DURATION"]),
    "exit_status": os.environ["EXIT_STATUS"],
    "tokens_input": int(os.environ.get("TOKENS_INPUT", 0)),
    "tokens_output": int(os.environ.get("TOKENS_OUTPUT", 0)),
    "tokens_reasoning": int(os.environ.get("TOKENS_REASONING", 0)),
    "tokens_cache_read": int(os.environ.get("TOKENS_CACHE_READ", 0)),
    "tokens_cache_write": int(os.environ.get("TOKENS_CACHE_WRITE", 0)),
    "cost_usd": float(os.environ.get("COST_USD", 0) or 0),
    "log_lines": int(os.environ.get("LOG_LINES", 0)),
    "log_file": os.environ["LOG_FILE"],
    "quantization": "n/a — modelo cloud",
    "runner_exit": os.environ.get("RUNNER_EXIT", "unknown"),
    "oracle_exit": os.environ.get("ORACLE_EXIT", "null"),
    "oracle_expected": os.environ.get("ORACLE_EXPECT", ""),
    "oracle_status": os.environ.get("ORACLE_STATUS", "sem-oraculo"),
    "oracle_cmd": os.environ.get("ORACLE_CMD", "")
}

runner_name = os.environ.get("RUNNER_NAME", "")
if runner_name:
    record["runner"] = runner_name

# E5-M6/R5: linha autossuficiente — o provider que serviu e o veredito da
# allowlist vão na linha; nenhum consumidor precisa re-resolver id no registry.
record["provider_efetivo"] = os.environ.get("PROVIDER_EFETIVO", "")
record["provider_efetivo_ref"] = os.environ.get("REF_EFETIVO", "")
record["allowlist_status"] = os.environ.get("ALLOWLIST_STATUS", "fora-do-escopo")
# T18: present only when run-with-fallback wrote the sidecar (LLMS_KERNEL=shadow).
ksd = os.environ.get("KERNEL_SHADOW_DIFF", "")
if ksd != "":
    record["kernel_shadow_diff"] = int(ksd) if ksd.isdigit() else ksd
# T19: additive; absent when LLMS_KERNEL is off / sidecar missing.
pvc = os.environ.get("POLICY_VERSION_CRATE", "")
pvs = os.environ.get("POLICY_VERSION_SHA", "")
if pvc or pvs:
    record["policy_version"] = {"crate": pvc, "kernel_sha": pvs}

with open(os.environ["LEDGER_FILE"], "a") as f:
    f.write(json.dumps(record, ensure_ascii=False) + "\n")
'

# Regra 41: telemetria + incidente de uso também no dispatch simples (background).
USAGE_RESULT="failed"
case "$ORACLE_STATUS" in
  passou) USAGE_RESULT="success" ;;
  sem-oraculo)
    case "$RUNNER_EXIT" in
      0) USAGE_RESULT="success" ;;
      killed) USAGE_RESULT="blocked" ;;
      *) USAGE_RESULT="failed" ;;
    esac
    ;;
  falhou) USAGE_RESULT="failed" ;;
esac
REPO_ROOT_FOR_USAGE="$(cd "$(dirname "$0")/.." && pwd)"
USAGE_ARGS=(
  --source dispatch
  --task "$TASK_NAME"
  --result "$USAGE_RESULT"
  --extra-json "{\"runner_exit\":\"$RUNNER_EXIT\",\"oracle_status\":\"$ORACLE_STATUS\",\"duration_s\":$DURATION,\"session_id\":\"${SESSION_ID:-}\"}"
)
[ -n "${SPEC_FILE:-}" ] && USAGE_ARGS+=(--spec "$SPEC_FILE")
[ -n "${ORACULO_CMD:-}" ] && USAGE_ARGS+=(--oracle "$ORACULO_CMD")
case "${RUNNER_EXIT:-}" in
  ''|unknown|killed) ;;
  *) USAGE_ARGS+=(--exit-code "$RUNNER_EXIT") ;;
esac
bash "$REPO_ROOT_FOR_USAGE/bin/emit-usage-feedback.sh" "${USAGE_ARGS[@]}" 2>/dev/null || true

# Close the live-run announce. Best effort: must not block the ledger or
# usage rows already written. One run_finished per run, and only when the
# dispatch exported a run id.
if [ -n "${ORACFIT_RUN_ID:-}" ]; then
  EVENT_STATUS=fail
  EVENT_REASON=runner_nonzero
  case "$USAGE_RESULT" in
    success) EVENT_STATUS=pass; EVENT_REASON="" ;;
    blocked) EVENT_REASON=runner_killed ;;
    failed)
      if [ "$ORACLE_EXIT" != "null" ]; then
        EVENT_REASON=oracle_failed
      elif [ "$RUNNER_EXIT" = "killed" ] || [ "$RUNNER_EXIT" = "unknown" ]; then
        EVENT_REASON=runner_killed
      fi
      ;;
  esac
  # shellcheck source=lib-oracfit-events.sh
  source "$BIN_DIR/lib-oracfit-events.sh" || true
  if [ "$EVENT_STATUS" = "pass" ]; then
    oracfit_emit_event run_finished status=pass oracle_exit="$ORACLE_EXIT" || true
  else
    oracfit_emit_event run_finished status=fail reason="${EVENT_REASON:-runner_nonzero}" oracle_exit="$ORACLE_EXIT" || true
  fi
fi

rm -f "$META_FILE" "$EFETIVO_FILE" "$KERNEL_FILE"
# A caller that waits on the exit file sets DISPATCH_KEEP_EXIT=1 and removes it itself: otherwise this
# line can win the race and a plan that ran out looks like a timeout (bin/dispatch-fleet.py).
[ "${DISPATCH_KEEP_EXIT:-0}" = "1" ] || rm -f "$EXIT_FILE"
# Another run may own the lock by now: remove it only while it still names this one.
[ -n "${DISPATCH_LOCK_FILE:-}" ] && [ "$(cat "$DISPATCH_LOCK_FILE" 2>/dev/null)" = "$PID" ] && rm -f "$DISPATCH_LOCK_FILE"

exit 0
