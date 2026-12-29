#!/bin/bash
# Proof: bin/lib-oracfit-rate-limit.sh wants to compensate the whole-second
# clock of BSD/macOS (where `date +%s%3N` prints "17000000003N"): it sets
# ORACFIT_RATE_LIMIT_COARSE_CLOCK=true inside $(oracfit_rate_limit_now_ms).
# That is a subshell, so the gate never sees the flag, the "+999" of its own
# comment never runs, and the wait stays up to one second shorter than the
# declared pause.
#
# The real library is sourced from the repo. `date` is a shim that answers
# exactly like the BSD date from a file-held clock, and `sleep` only measures.
set -uo pipefail

NAME="lib-oracfit-rate-limit.sh"
ROOT=""
DIR="$(cd "$(dirname "$0")" && pwd)"
while [ "$DIR" != "/" ]; do
  [ -f "$DIR/bin/$NAME" ] && { ROOT="$DIR"; break; }
  DIR="$(dirname "$DIR")"
done
[ -n "$ROOT" ] || { echo "repo root with bin/$NAME not found above this proof" >&2; exit 2; }
LIB="$ROOT/bin/$NAME"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/rate-limit-coarse.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/bin"
REAL_DATE="$(command -v date)"
cat >"$WORK/bin/date" <<EOF
#!/bin/bash
# BSD/macOS date: %N is not a conversion there, the digit and the N print literally.
case "\$1" in
  *%*N*) printf '%s3N\n' "\$(cat "\$FAKE_CLOCK")" ;;
  +%s)   cat "\$FAKE_CLOCK" ;;
  *)     exec "$REAL_DATE" "\$@" ;;
esac
EOF
chmod +x "$WORK/bin/date"
export PATH="$WORK/bin:$PATH"
export FAKE_CLOCK="$WORK/clock"
printf '%s' 1700000000 >"$FAKE_CLOCK"
case "$(date +%s%3N)" in
  ''|*[!0-9]*) ;;
  *) echo "fixture error: the date shim did not emulate the BSD clock" >&2; exit 2 ;;
esac

SLEPT_MS=0
sleep() {
  local s="${1%.*}" ms="${1#*.}"
  SLEPT_MS=$((SLEPT_MS + s * 1000 + 10#$ms))
}

# shellcheck source=/dev/null
source "$LIB"

# One dispatch ends at 1700000000.95; the clock only shows 1700000000.
oracfit_rate_limit_record_call "model:probe"
# The next call of the same model is gated at 1700000001.05 (0.1 s later); the
# clock shows 1700000001. Declared pause: 2 s.
printf '%s' 1700000001 >"$FAKE_CLOCK"
oracfit_rate_limit_gate 2 "attempt 2" "" "model:probe" 2>/dev/null

if [ "$SLEPT_MS" -ge 1999 ]; then
  exit 0
fi
echo "BUG SHOWN: expected a wait of 1999 ms after a 1000 ms gap read on a whole-second clock (the gate adds the second it cannot see, per its own comment), got ${SLEPT_MS} ms: the flag is set inside \$(oracfit_rate_limit_now_ms), a subshell, so the gate never sees it"
exit 1
