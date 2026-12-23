#!/bin/bash
# Proof: bin/lib-oracfit-gauntlet.sh oracfit_gauntlet_run_critic reads _gauntlet_lib_dir,
# which is only declared inside the else-branch that runs when ORACFIT_ROOT/bin/with-timeout.sh
# is missing. With ORACFIT_ROOT set (the normal install) and a `critic_model_ref: tier:*`,
# the case-branch touches an unset variable under `set -u` and the critic never runs.
#
# The caller (bin/dispatch-stages.sh) runs with `set -euo pipefail`; this proof does the same.
# Exits 1 with BUG SHOWN while the defect exists, 0 once the tier critic is dispatched.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
T="$(mktemp -d "${TMPDIR:-/tmp}/hunt-critic.XXXXXX")"
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/tmp" "$T/home" "$T/work"
export TMPDIR="$T/tmp" HOME="$T/home" LANG=C.UTF-8
export ORACFIT_ROOT="$ROOT" ORACFIT_WORKDIR="$T/work" ORACFIT_RUN_ID="critic-proof"
export ORACFIT_NTFY_TOPIC=""

set -euo pipefail
# shellcheck source=../bin/lib-oracfit-root.sh
source "$ROOT/bin/lib-oracfit-root.sh"
# shellcheck source=../bin/lib-oracfit-events.sh
source "$ROOT/bin/lib-oracfit-events.sh"
# shellcheck source=../bin/lib-oracfit-preflight.sh
source "$ROOT/bin/lib-oracfit-preflight.sh"
# shellcheck source=../bin/lib-oracfit-gauntlet.sh
source "$ROOT/bin/lib-oracfit-gauntlet.sh"

cat >"$T/mode.yaml" <<'YAML'
id: critic_proof
version: "1"
stages:
  - role: run
    model_ref: driver-model
    oracle: true
gauntlet:
  enabled: true
  inject_feedback: true
  until_approved: true
  safety_ceiling: 4
  critic_model_ref: tier:mid
YAML

# A registry the tier resolves against, offline: tier:mid -> deepseek-v4-pro, no credential needed.
cat >"$T/registry.json" <<'JSON'
{"models": [{"id": "deepseek-v4-pro", "provider": "fake", "tier": "paid"}]}
JSON
export MODEL_REGISTRY="$T/registry.json"

# The runner the critic is dispatched through: records the call, answers a valid critic JSON.
cat >"$T/fake-runner.sh" <<'SH'
#!/bin/bash
printf '%s\n' "$1" >>"${CRITIC_CALLS:?}"
echo '{"biggest_gap":"CRITIC GAP: the price table is missing","must_fix":["add the price table"],"pick":"oracle"}'
SH
chmod +x "$T/fake-runner.sh"
export DISPATCH_RUNNER="$T/fake-runner.sh" CRITIC_CALLS="$T/critic-calls.log"
: >"$CRITIC_CALLS"

printf 'ORACLE FAIL: decision REJECTED - no price table\n' >"$T/oracle.log"
: >"$T/accum.md"
: >"$T/barra.md"

gap="$(oracfit_gauntlet_run_critic "$T/mode.yaml" driver-model "$T/oracle.log" "$T/accum.md" 1 "$T/barra.md" 2>"$T/stderr.log")" || true

calls="$(wc -l <"$CRITIC_CALLS" | tr -d ' ')"
leaked="$(find "$TMPDIR" -maxdepth 1 -name 'oracfit-critic-*' | wc -l | tr -d ' ')"
if [ "$calls" -eq 1 ] && [ -n "$gap" ] && grep -q "Single biggest remaining gap: CRITIC GAP" "$T/accum.md" && [ "$leaked" -eq 0 ]; then
  exit 0
fi
echo "BUG SHOWN: expected the tier:mid critic to be dispatched once and its gap appended to the feedback, got runner_calls=$calls gap='$gap' leaked_critic_specs=$leaked error='$(head -1 "$T/stderr.log")'"
exit 1
