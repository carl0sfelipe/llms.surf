#!/bin/bash
# tests/test-world-atlas.sh — the bay tells the truth: what the map says about a run must be what the
# logs prove, nothing private may reach the page, and the coast must be walkable where it says it is.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/shop-wt-a/.dispatch/logs" "$TMP/shop-wt-b/.dispatch/logs" "$TMP/none"
row() { printf '{"ts":"2026-01-0%sT00:00:%sZ","run_id":"%s","type":"%s"%s}\n' "$1" "$2" "$3" "$4" "${5:-}"; }
{
  row 1 00 proven run_started ',"task":"checkout-fix","model_id":"glm-5.3-flash"'
  row 1 05 proven tool_call
  row 1 10 proven gauntlet_feedback ',"attempt":"1","biggest_gap":"total wrong for ana@shop.test at 10.1.2.3"'
  row 1 20 proven oracle_result ',"exit":"0","attempt":"2"'
  row 1 30 proven run_finished ',"status":"pass","attempt":"2"'
  row 2 00 unproven run_started ',"task":"menu-ui","model_id":"deepseek-v4"'
  row 2 09 unproven run_finished ',"status":"ok"'
  row 3 00 fell run_started ',"task":"menu-ui-secretname","model_id":"grok-4"'
  row 3 09 fell run_finished ',"status":"fail","oracle_exit":"1"'
  row 4 00 stopped run_started ',"task":"menu-ui","model_id":"grok-4"'
  row 5 00 refused preflight_result ',"pass":"false","step":"check-spec","reason":"x"'
  echo 'not json'
} > "$TMP/shop-wt-a/.dispatch/logs/events.jsonl"
cp "$TMP/shop-wt-a/.dispatch/logs/events.jsonl" "$TMP/shop-wt-b/.dispatch/logs/"
{
  echo '{"name":"01-deploy","executor":"glm","start":"2026-01-06T00:00:00Z","seconds":60,"result":"error","project":"ops"}'
  echo '{"name":"02-deploy","executor":"glm","start":"2026-01-06T01:00:00Z","seconds":90,"result":"ok","project":"ops"}'
} > "$TMP/queue.jsonl"
python3 "$REPO_ROOT/bin/world-atlas.py" --root "$TMP" --ledger "$TMP/queue.jsonl" --incidents "$TMP/none" --redact secretname --out "$TMP/a.json" > /dev/null
python3 "$REPO_ROOT/bin/world-atlas.py" --root "$TMP" --ledger "$TMP/queue.jsonl" --out "$TMP/b.json" > /dev/null
python3 -I - "$TMP/a.json" "$TMP/b.json" <<'PY'
import json, sys
raw = open(sys.argv[1], encoding="utf-8").read()
a, b = json.loads(raw), json.load(open(sys.argv[2], encoding="utf-8"))
runs = {r["id"]: r for r in a["runs"]}
assert len(runs) == len(a["runs"]) == 6, "a copied worktree must not double its runs, a refused one is not a run"
assert {k: runs[k]["state"] for k in ("proven", "unproven", "fell", "stopped")} == {
    "proven": "verified", "unproven": "delivered", "fell": "failed", "stopped": "abandoned"}
assert runs["proven"]["project"] == "shop" and runs["proven"]["seconds"] == 30 and runs["proven"]["attempts"] == 2
queue = [r for r in a["runs"] if r["project"] == "ops"]
assert [r["state"] for r in queue] == ["failed", "delivered"], "a queue without an oracle never proves anything"
assert queue[1]["attempts"] == 2, "the same task sent again is its next attempt"
glm = next(x for x in a["boards"] if x["name"] == "GLM")
assert (glm["runs"], glm["good"], glm["verified"], glm["rescued"]) == (3, 2, 1, 2), glm
for private in ("ana@shop.test", "10.1.2.3", "secretname"):
    assert private not in raw, private
assert sum(bool(s["seed"]) for s in a["specs"]) == 7, "the founding boxes are shown even while empty"
assert a["totals"]["lessons"] == 0 and b["totals"]["lessons"] > 50
PY
cat > "$TMP/coast.mjs" <<'JS'
import assert from 'node:assert';
const web = process.argv[2];
const { waveAt, crestZ, crestHeight, SETS } = await import(`${web}/waves.js`);
const { ground, deck, shoreZ, ISLAND, HEAD, BRIDGE } = await import(`${web}/land.js`);
for (let x = -85; x <= 85; x += 5) for (let z = -45; z <= 26; z += 5) assert(Math.abs(ground(x, z) - 1.5) < 0.02, `street not flat at ${x},${z}`);
for (let z = BRIDGE.from; z <= BRIDGE.to; z++) assert(deck(BRIDGE.x, z) > 0.8, `bridge under water at ${z}`);
assert(ground(ISLAND.x, ISLAND.z) > 1 && ground(HEAD.x, HEAD.z) > 1 && ground(0, shoreZ(0) + 20) < -2);
let best = 0;
for (let t = 0; t < 30; t += 0.5) for (let k = 0; k < SETS; k++) {
  const zc = crestZ(k, t); if (zc < 70 || zc > 118) continue;
  const w = waveAt(0, zc, t); assert(w.crest === k && Math.abs(w.swell - crestHeight(k, 0, zc)) < 1e-9); best = Math.max(best, w.swell);
}
assert(best > 1.5, 'there must be a wave worth riding');
JS
node "$TMP/coast.mjs" "$REPO_ROOT/kernel/surf-bus/web/bay"
for f in "$REPO_ROOT"/kernel/surf-bus/web/bay/*.js "$REPO_ROOT"/kernel/surf-bus/web/bay/locales/*.js; do node --check "$f"; done
echo "PASS test-world-atlas"
