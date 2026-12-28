#!/bin/bash
# tests/test-only-allowed-models.sh — DeepSeek defaults never pick V4 Pro.
#
# The owner's rule: from DeepSeek, only V4.1 Flash until V5 Pro exists.
# Checks tier:mid and tier:expensive with and without V4 Pro in the registry,
# a registry without V4.1 Flash, and the default dispatch-escalate modes 2/3.

set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOADER="$ROOT/bin/lib-oracfit-mode-loader.py"
ESCALATE="$ROOT/bin/dispatch-escalate.sh"
TMP="$(mktemp -d /tmp/only-allowed-models.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

pass=0
fail=0
ok() { echo "  PASS: $1"; pass=$((pass + 1)); }
not() { echo "  FAIL: $1"; fail=$((fail + 1)); }

FLASH="deepseek-v4.1-flash"
BANNED="deepseek-v4-pro"

# Temporary registries: one with V4 Pro and Flash, one without V4 Pro.
python3 - "$TMP" "$FLASH" "$BANNED" <<'PY'
import json, sys
out, flash, banned = sys.argv[1], sys.argv[2], sys.argv[3]
flash_row = {"id": flash, "provider": "fixture", "tier": "paid"}
pro_row = {"id": banned, "provider": "fixture", "tier": "paid"}
with open(out + "/with-pro.json", "w", encoding="utf-8") as fh:
    json.dump({"models": [pro_row, flash_row]}, fh)
with open(out + "/without-pro.json", "w", encoding="utf-8") as fh:
    json.dump({"models": [flash_row]}, fh)
PY

# Real registry copies: with and without V4 Pro. V4.1 Flash is absent there.
python3 - "$ROOT/model-registry.json" "$TMP" "$BANNED" <<'PY'
import json, sys
src, out, banned = sys.argv[1], sys.argv[2], sys.argv[3]
data = json.load(open(src, encoding="utf-8"))
with open(out + "/real-with-pro.json", "w", encoding="utf-8") as fh:
    json.dump(data, fh, ensure_ascii=False)
data["models"] = [m for m in data["models"] if m.get("id") != banned]
with open(out + "/real-without-pro.json", "w", encoding="utf-8") as fh:
    json.dump(data, fh, ensure_ascii=False)
PY

check_resolve() {  # check_resolve <label> <tier> <registry> <expected-or-empty>
  local label="$1" tier="$2" reg="$3" want="$4" out rc=0
  out="$(python3 "$LOADER" resolve-tier "$tier" --registry "$reg" 2>/dev/null)" || rc=$?
  if [ "$rc" -ne 0 ] || [ -z "$out" ]; then
    not "$label: $tier failed (rc=$rc out='$out')"
  elif [ "$out" = "$BANNED" ] || printf '%s' "$out" | grep -q "v4-pro"; then
    not "$label: $tier picked forbidden model '$out'"
  elif [ -n "$want" ] && [ "$out" != "$want" ]; then
    not "$label: $tier expected '$want', got '$out'"
  else
    ok "$label: $tier -> $out"
  fi
}

echo "== default tiers with V4 Pro and V4.1 Flash in the registry"
for tier in tier:mid tier:expensive; do
  check_resolve "with-pro" "$tier" "$TMP/with-pro.json" "$FLASH"
done

echo "== default tiers without V4 Pro in the registry"
for tier in tier:mid tier:expensive; do
  check_resolve "without-pro" "$tier" "$TMP/without-pro.json" "$FLASH"
done

echo "== real registry without V4.1 Flash entry (must still resolve, never V4 Pro)"
for tier in tier:mid tier:expensive; do
  check_resolve "real-with-pro" "$tier" "$TMP/real-with-pro.json" ""
  check_resolve "real-without-pro" "$tier" "$TMP/real-without-pro.json" ""
done

echo "== missing registry falls back to defaults without V4 Pro"
for tier in tier:mid tier:expensive; do
  check_resolve "no-registry" "$tier" "$TMP/absent.json" ""
done

echo "== dispatch-escalate default modes 2 and 3"
SPEC="$TMP/escalate-spec.md"
cat >"$SPEC" <<'EOF'
# Escalation default tier fixture

## Oracle
- command: true
- expected exit: 0
EOF
LOG_DIR="$TMP/escalate-logs"
mkdir -p "$LOG_DIR"
for mode in 2 3; do
  rc=0
  err="$(env -u DISPATCH_TIERS LOG_DIR="$LOG_DIR" \
    bash "$ESCALATE" "$SPEC" "default-mode-$mode" --mode "$mode" 2>&1 >/dev/null)" || rc=$?
  if [ "$rc" -ne 0 ]; then
    not "dispatch-escalate mode $mode failed (rc=$rc): $err"
  elif printf '%s' "$err" | grep -q "v4-pro"; then
    not "dispatch-escalate mode $mode still uses V4 Pro: $err"
  elif ! printf '%s' "$err" | grep -qF "opencode-go/$FLASH"; then
    not "dispatch-escalate mode $mode lacks opencode-go/$FLASH: $err"
  else
    ok "dispatch-escalate mode $mode uses opencode-go/$FLASH"
  fi
done

echo
echo "=== RESULTS: $pass passed, $fail failed ==="
[ "$fail" -eq 0 ]
