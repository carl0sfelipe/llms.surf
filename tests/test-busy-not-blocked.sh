#!/bin/bash
# tests/test-busy-not-blocked.sh — a silent runner that uses CPU must not be killed by the silence watchdog.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMPDIR=$(mktemp -d /tmp/dispatch-test-blocked.XXXXXX)
trap 'rm -rf "$TMPDIR"' EXIT

LOG_DIR="$TMPDIR/logs"
PID_DIR="$TMPDIR/pids"
ARTEFATO="$TMPDIR/artefato.md"
FAKE_RUNNER="$TMPDIR/fake-runner.sh"
SPEC_FILE="$TMPDIR/spec.md"

mkdir -p "$LOG_DIR" "$PID_DIR"

# english-ok-begin: the artifact template has Portuguese field names
cat > "$ARTEFATO" << 'EOF'
---
id: "test-artefact"
schema: 1
status: in-progress
owner: "test"
modelo: "test-model"
tentativas: 1
bloqueio: false
evidencia: ""
---

## Objetivo

Teste de bloqueio por watchdog.

## Passos

- Passo 1

## Resultado

Esperado: artefato com status blocked.
EOF
# english-ok-end

cat > "$FAKE_RUNNER" << 'EOF'
#!/bin/bash
end=$((SECONDS+40)); while [ $SECONDS -lt $end ]; do :; done
EOF
chmod +x "$FAKE_RUNNER"

# dispatch.sh runs oracfit_preflight before it dispatches: the spec has to pass check-spec, facts
# and check-oracle, and the oracle has to FAIL in the workdir.
echo "not yet" > "$TMPDIR/alvo.txt"
cat > "$SPEC_FILE" << 'EOF'
# Task: mark the target (fixture of the watchdog test)

Do not invent numbers, dates or sources beyond those listed.
Never use declare const as a workaround — import for real.

## Verified data
- alvo.txt exists in the workdir (verified)

## Verification
VERIFICATION: grep -q done alvo.txt

## Oracle
- command: grep -q done alvo.txt
EOF

( cd "$TMPDIR" && DISPATCH_RUNNER="$FAKE_RUNNER" \
  LOG_DIR="$LOG_DIR" \
  PID_DIR="$PID_DIR" \
  DISPATCH_ARTEFATO="$ARTEFATO" \
  DISPATCH_SILENT_LIMIT=10 \
  bash "$REPO_ROOT/bin/dispatch.sh" "test-model" "$SPEC_FILE" "test-blocked" ) || true

echo "=== waiting for the watchdog (sleep 25) ==="
sleep 25

echo "=== artifact ==="
cat "$ARTEFATO"

if grep -q "^status: blocked" "$ARTEFATO"; then
  echo "FAIL: a working runner (CPU) was killed as stuck"
  exit 1
fi
echo "PASS: a silent runner that uses CPU was not killed by the silence watchdog"
