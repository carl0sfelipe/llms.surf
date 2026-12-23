#!/usr/bin/env bash
# Each file in tests/regressions/ shows one defect that was real: it exits 0 while the defect stays fixed.
# They run at the same time and never call a model.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
for proof in tests/regressions/*.py; do
  name=$(basename "$proof" .py)
  (timeout 90 python3 -B "$proof" > "$out/$name" 2>&1; echo $? > "$out/$name.exit") &
done
wait
fail=0
for exit_file in "$out"/*.exit; do
  name=$(basename "$exit_file" .exit)
  if [ "$(cat "$exit_file")" = 0 ]; then echo "PASS $name"; else echo "FAIL $name"; tail -3 "$out/$name"; fail=1; fi
done
exit $fail
