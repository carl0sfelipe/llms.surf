#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"

usage() {
  cat <<EOF
Usage: $(basename "$0") --class CLASS
       $(basename "$0") --auto --spec FILE [--telemetry-dir DIR] [--systemone-endpoint URL]
                          [--library-dir DIR] [--cli ADAPTER]

Classify a dispatch task before preflight.

Arguments:
  --class CLASS  One of: MECANICO_TRANSFORM, CODE, BUGFIX, T0, COPY, ARCH, SCAFFOLD
  --auto         Smart Auto Mode: print a JSON decision with the cheapest model
                 and effort expected to pass the oracle (bin/classify_auto.py).
  --spec FILE    Spec for --auto (.json, .yaml, .yml or legacy .md).
  --cli ADAPTER  Only models this adapter can run (claude-code, opencode, ...).
                 Default: the adapter DISPATCH_RUNNER points at; "any" = no filter.
  --library-dir  Spec library root for the relay review gate
                 (default <repo>/.dispatch/library).
  --help         Print this help and exit.

Exit status:
  0  Allowed (MECANICO_TRANSFORM, CODE, BUGFIX) — task suitable for dispatch.
  1  Rejected (any other class) — use the shell/orchestrator directly.
  2  Usage error.
  3  Refused by the relay review gate: the spec is under
     .dispatch/library/quarantine, or declares library_source: relay
     without an approval record (bin/spec-library.sh review + approve).
EOF
}

# Milestone 2 review gate, shell side: a spec under the relay quarantine is never
# dispatchable. classify_auto.py repeats this check (resolving symlinks) and adds
# the approval-record check for library_source: relay; both exit 3 with JSON.
# The quarantine lives under <repo>/.dispatch/library, or under --library-dir.
refuse_quarantined_spec() {
  local i spec_arg spec_abs lib_dir escaped
  lib_dir="$SCRIPT_DIR/../.dispatch/library"
  for ((i = 0; i < ${#auto_args[@]}; i++)); do
    if [ "${auto_args[$i]}" = "--library-dir" ] && [ $((i + 1)) -lt ${#auto_args[@]} ]; then
      lib_dir="${auto_args[$((i + 1))]}"
    fi
  done
  lib_dir="$(cd "$lib_dir" 2>/dev/null && pwd -P)" || return 0
  for ((i = 0; i < ${#auto_args[@]}; i++)); do
    [ "${auto_args[$i]}" = "--spec" ] || continue
    [ $((i + 1)) -lt ${#auto_args[@]} ] || continue
    spec_arg="${auto_args[$((i + 1))]}"
    [ -n "$spec_arg" ] || continue
    spec_abs="$(cd "$(dirname "$spec_arg")" 2>/dev/null && pwd -P)/$(basename "$spec_arg")" || continue
    case "$spec_abs" in
      "$lib_dir/quarantine/"*)
        escaped="${spec_abs//\\/\\\\}"
        escaped="${escaped//\"/\\\"}"
        printf '{"event": "classify_dispatch_refused", "reason": "quarantined_spec", "error": "spec is in the relay quarantine: review and approve it before dispatch", "spec": "%s"}\n' "$escaped"
        exit 3
        ;;
    esac
  done
}

class_arg=
auto_mode=false
auto_args=()

while [ $# -gt 0 ]; do
  case "$1" in
    --help)
      usage
      exit 0
      ;;
    --class)
      shift
      if [ $# -eq 0 ]; then
        echo "ERROR: --class requires a value" >&2
        exit 2
      fi
      class_arg="$1"
      ;;
    --auto)
      auto_mode=true
      ;;
    --spec|--telemetry-dir|--systemone-endpoint|--registry|--library-dir|--cli|--policy)
      if [ $# -lt 2 ]; then
        echo "ERROR: $1 requires a value" >&2
        exit 2
      fi
      auto_args+=("$1" "$2")
      shift
      ;;
    *)
      echo "ERROR: Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
  shift
done

if [ "$auto_mode" = true ]; then
  [ -n "$class_arg" ] && auto_args+=(--task-class "$class_arg")
  refuse_quarantined_spec
  exec python3 "$SCRIPT_DIR/classify_auto.py" "${auto_args[@]}"
fi

if [ -z "$class_arg" ]; then
  echo "ERROR: --class is required" >&2
  usage >&2
  exit 2
fi

case "$class_arg" in
  MECANICO_TRANSFORM|CODE|BUGFIX)
    echo "allowed=true class=$class_arg"
    exit 0
    ;;
  T0|COPY|ARCH|SCAFFOLD)
    echo "allowed=false class=$class_arg"
    echo "Class '$class_arg' is not supported for dispatch via the model runner." >&2
    echo "Use the shell/orchestrator directly (rule 40)." >&2
    exit 1
    ;;
  *)
    echo "ERROR: Unknown class: $class_arg" >&2
    usage >&2
    exit 2
    ;;
esac
