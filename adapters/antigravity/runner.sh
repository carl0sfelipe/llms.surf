#!/bin/bash
# runner.sh — Antigravity CLI (`agy`) implementation of core/runner-contract.md
# Usage: runner.sh <model_id> <spec_file> [--session ID] [--fork]
#
# Invocation copied from the owner's working Antigravity queue (agy-ponte, bin/ponte.sh):
#   agy -p "<prompt>" --model <id> --output-format json [--dangerously-skip-permissions]
# The JSON reply has: conversation_id, status (SUCCESS on success), response, duration_seconds,
# num_turns, usage{input_tokens, output_tokens, thinking_tokens, cache_read_tokens, total_tokens}.
# The response text is printed on stdout, so bin/oracfit-thinking-tee.py turns it into
# `thinking` events that the panel shows. Live streaming is NOT verified (see DISCOVERY.md).
#
# Model resolution follows the contract: the id must be in model-registry.json with
# cli_hints.agy; otherwise exit 3 (never invent a model id).
#
# Exit codes (RNF-04): 0=ok, 1=error, 2=rate-limit, 3=usage error, 4=quota exhausted
set -uo pipefail

MODEL_ID="${1:?Usage: runner.sh <model_id> <spec_file> [--session ID] [--fork]}"
SPEC_FILE="${2:?Usage: runner.sh <model_id> <spec_file> [--session ID] [--fork]}"
shift 2

SPEC_FILE="$(cd "$(dirname "$SPEC_FILE")" && pwd)/$(basename "$SPEC_FILE")"
if [ -n "${ORACFIT_WORKDIR:-}" ]; then
  cd "$ORACFIT_WORKDIR" || { echo "runner.sh (antigravity): workdir missing: $ORACFIT_WORKDIR" >&2; exit 3; }
fi

while [ $# -gt 0 ]; do
  case "$1" in
    --session) shift 2 ;;  # agy -p has no verified resume flag: every attempt is a fresh session
    --fork) shift ;;
    *) echo "runner.sh (antigravity): unknown flag: $1" >&2; exit 3 ;;
  esac
done

[ -f "$SPEC_FILE" ] || { echo "runner.sh (antigravity): spec_file not found: $SPEC_FILE" >&2; exit 1; }

ADAPTER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$ADAPTER_DIR/../.." && pwd)"
MODEL_REGISTRY="${MODEL_REGISTRY:-$REPO_ROOT/model-registry.json}"
[ -f "$MODEL_REGISTRY" ] || { echo "runner.sh (antigravity): model-registry.json not found: $MODEL_REGISTRY" >&2; exit 3; }

AGY_HINT=$(python3 - "$MODEL_REGISTRY" "$MODEL_ID" <<'PY'
import json, sys
reg, wanted = sys.argv[1], sys.argv[2]
for m in json.load(open(reg)).get("models", []):
    hint = (m.get("cli_hints") or {}).get("agy", "")
    if hint and wanted in (m.get("id"), hint):
        print(hint)
        break
PY
)
if [ -z "$AGY_HINT" ]; then
  echo "runner.sh (antigravity): $MODEL_ID has no cli_hints.agy in $MODEL_REGISTRY — measure it first (fluxos/verify/SKILL.md)" >&2
  exit 3
fi

AGY_BIN="${AGY_BIN:-agy}"
AGY_TIMEOUT="${AGY_TIMEOUT:-30m}"
ARGS=(-p "$(cat "$SPEC_FILE")" --model "$AGY_HINT" --output-format json)
# SAFETY (RF-01.1): skipping permission prompts only with DISPATCH_UNSAFE=1, like claude-code.
[ "${DISPATCH_UNSAFE:-0}" = "1" ] && ARGS+=(--dangerously-skip-permissions)

ERR_FILE="$(mktemp)"
trap 'rm -f "$ERR_FILE"' EXIT
OUTPUT=$(timeout "$AGY_TIMEOUT" "$AGY_BIN" "${ARGS[@]}" 2>"$ERR_FILE")
EXIT_CODE=$?

SUMMARY=$(printf '%s' "$OUTPUT" | python3 -c '
import json, sys
try:
    doc = json.loads(sys.stdin.read())
except ValueError:
    sys.exit(1)
print(doc.get("status", ""))
print(json.dumps({"in_tok": (doc.get("usage") or {}).get("input_tokens", 0),
                  "out_tok": (doc.get("usage") or {}).get("output_tokens", 0),
                  "thinking_tok": (doc.get("usage") or {}).get("thinking_tokens", 0),
                  "cache_read_tok": (doc.get("usage") or {}).get("cache_read_tokens", 0),
                  "duration_s": doc.get("duration_seconds")}))
sys.stdout.write(doc.get("response") or "")
' 2>/dev/null)
PARSED=$?

if [ "$PARSED" -eq 0 ]; then
  STATUS=$(printf '%s\n' "$SUMMARY" | sed -n 1p)
  COST_LINE=$(printf '%s\n' "$SUMMARY" | sed -n 2p)
  printf '%s\n' "$SUMMARY" | sed -n '3,$p'
  [ -n "${ORACFIT_COST_FILE:-}" ] && printf '%s\n' "$COST_LINE" >> "$ORACFIT_COST_FILE"
else
  STATUS=""
  printf '%s\n' "$OUTPUT"
fi
cat "$ERR_FILE" >&2

ALL="$OUTPUT $(cat "$ERR_FILE")"
# The response of a SUCCESS reply is the model's own text, and the reply carries token counts: "429" or
# "quota" in either is not an error. A reply that succeeded is classified by its stderr only.
if [ "$PARSED" -eq 0 ] && [ "$STATUS" = "SUCCESS" ] && [ "$EXIT_CODE" -eq 0 ]; then
  ALL=$(cat "$ERR_FILE")
fi
if printf '%s' "$ALL" | grep -qiE '429|rate.?limit|resource.?exhausted'; then
  exit 2
fi
if printf '%s' "$ALL" | grep -qiE 'quota'; then
  exit 4
fi
if printf '%s' "$ALL" | grep -qiE 'not logged in|unauthenticated|login required'; then
  echo "runner.sh (antigravity): auth — sign in with \`agy\` interactively" >&2
  exit 3
fi
[ "$EXIT_CODE" -eq 124 ] && { echo "runner.sh (antigravity): timeout after $AGY_TIMEOUT" >&2; exit 1; }
[ "$EXIT_CODE" -ne 0 ] && exit 1
[ "$PARSED" -ne 0 ] && { echo "runner.sh (antigravity): reply was not JSON" >&2; exit 1; }
[ "$STATUS" = "SUCCESS" ] || { echo "runner.sh (antigravity): status=$STATUS" >&2; exit 1; }
exit 0
