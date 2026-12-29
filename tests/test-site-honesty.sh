#!/bin/bash
# test-site-honesty.sh — the public site may not invent a count.
#
# DATA.stats in site/app.js must equal what git actually contains.
# A decorative count that doesn't match the tree is an incident, not marketing.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$ROOT/site/app.js"
fail() { echo "FAIL: $*" >&2; exit 1; }
[ -f "$APP" ] || fail "site/app.js missing"

extract() {
  local key="$1"
  python3 - "$APP" "$key" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
# grab the stats object only
m = re.search(r"stats:\s*\{(.*?)\n\s*\}", text, re.S)
if not m:
    sys.exit("stats block not found")
block = m.group(1)
key = sys.argv[2]
km = re.search(rf"{re.escape(key)}:\s*(\d+|\"[^\"]+\")", block)
if not km:
    sys.exit(f"key {key} not found")
print(km.group(1).strip('"'))
PY
}

incidents_disk=$(find "$ROOT/incidents" -name '*.md' ! -name README.md ! -path '*/uso/*' | wc -l | tr -d ' ')
models_disk=$(python3 -c "import json; print(len(json.load(open('$ROOT/model-registry.json'))['models']))")
modes_disk=$(find "$ROOT/core/modes" -name '*.yaml' | wc -l | tr -d ' ')
# An adapter is a directory with a runner.sh — a model runner. adapters/systemd
# only ships unit files (no model behind it) and does not count as an adapter.
adapters_disk=$(find "$ROOT/adapters" -mindepth 1 -maxdepth 1 -type d ! -name stub -exec test -f '{}/runner.sh' \; -print | wc -l | tr -d ' ')
stub_disk=$(find "$ROOT/adapters" -mindepth 1 -maxdepth 1 -type d -name stub | wc -l | tr -d ' ')
suites_disk=$(find "$ROOT/tests" -maxdepth 1 -name 'test-*.sh' | wc -l | tr -d ' ')
version_disk=$(tr -d ' \n' < "$ROOT/VERSION")

incidents_js=$(extract incidents)
models_js=$(extract models)
modes_js=$(extract modes)
adapters_js=$(extract adapters)
stub_js=$(extract adaptersStub)
suites_js=$(extract suites)
version_js=$(extract version)

check() {
  local name="$1" js="$2" disk="$3"
  if [ "$js" != "$disk" ]; then
    fail "$name: site/app.js has $js, tree has $disk"
  fi
  echo "ok $name=$disk"
}

check incidents "$incidents_js" "$incidents_disk"
check models "$models_js" "$models_disk"
check modes "$modes_js" "$modes_disk"
check adapters "$adapters_js" "$adapters_disk"
check adaptersStub "$stub_js" "$stub_disk"
check suites "$suites_js" "$suites_disk"
check version "$version_js" "$version_disk"

# The landing sells the dispatcher in this repo. It must not advertise a
# hosted-inference product that does not exist.
if grep -qiE 'hosted inference is not live|hosted swell|llms\.surf swell' "$ROOT/site/index.html" "$APP" "$ROOT/site/readme.html" "$ROOT/site/v4-plan.html"; then
  fail "site advertises hosted swell — there is no product yet"
fi
if grep -E 'tps: [0-9]' "$APP"; then
  fail "numeric tps in DATA — do not invent a hosted cell"
fi

# Pages exist.
for f in index.html readme.html incidents.html v4-plan.html blog/index.html styles.css logo.svg app.js journey.js llms.txt; do
  [ -f "$ROOT/site/$f" ] || fail "site/$f missing"
done

# llms.txt is the agent surface — same counts as DATA.stats, no invented product.
LLMS="$ROOT/site/llms.txt"
grep -q "version: $version_disk" "$LLMS" || fail "llms.txt version != VERSION"
grep -q "incidents: $incidents_disk" "$LLMS" || fail "llms.txt incidents != tree"
grep -q "models in registry: $models_disk" "$LLMS" || fail "llms.txt models != tree"
grep -q "modes: $modes_disk" "$LLMS" || fail "llms.txt modes != tree"
grep -q "adapters: $adapters_disk + $stub_disk stub" "$LLMS" || fail "llms.txt adapters != tree"
grep -q "test suites: $suites_disk" "$LLMS" || fail "llms.txt suites != tree"
# The alias map covers three modes (paddle, tow, surfcheck); the rest stay in
# git. The sentence said 17 when the tree had 20 modes - the same decay the
# badge check exists for, in prose.
other_modes=$(( modes_disk - 3 ))
grep -q "the $other_modes other modes" "$LLMS" || fail "llms.txt 'other modes' != tree ($other_modes)"
if grep -qiE 'hosted inference is not live|hosted swell' "$LLMS"; then
  fail "llms.txt advertises hosted swell — there is no product yet"
fi

# app.js overwrites the HTML at runtime, so a stale fallback is what a reader
# without JS (or a crawler) sees. The landing said 3.5.0 while app.js said 0.5.0.
# Every version and count written into the pages must equal the tree too.
# site/blog/ is excluded: a post is a dated record.
python3 - "$ROOT" "$version_disk" "$incidents_disk" "$models_disk" "$modes_disk" \
  "$adapters_disk" "$stub_disk" "$suites_disk" <<'PY' || fail "hand-written version or count != tree"
import pathlib, re, sys

root = pathlib.Path(sys.argv[1])
keys = ["version", "incidents", "models", "modes", "adapters", "adaptersStub", "suites"]
tree = dict(zip(keys, sys.argv[2:]))
bad = []

def line_of(text, pos):
    return text.count("\n", 0, pos) + 1

def compare(path, text, pos, what, got, want):
    if got != want:
        bad.append(f"{path.relative_to(root)}:{line_of(text, pos)}: {what} is {got}, tree has {want}")

# x.y.z that is not part of a longer dotted number and not an npm pin (pkg@x.y.z)
SEMVER = re.compile(r"(?<![\d.@])\d+\.\d+\.\d+(?![\d.]*\d)")
pages = sorted((root / "site").glob("*.html"))
cut = root / "docs" / "PUBLIC-CUT.md"
for path in pages + [root / "site" / "llms.txt", cut]:
    text = path.read_text(encoding="utf-8")
    for m in SEMVER.finditer(text):
        compare(path, text, m.start(), "version", m.group(), tree["version"])
    for m in re.finditer(r'data-stat="(\w+)"[^>]*>([^<]*)<', text):
        if m.group(1) not in tree:
            bad.append(f"{path.relative_to(root)}:{line_of(text, m.start())}: unknown data-stat {m.group(1)}")
            continue
        compare(path, text, m.start(), m.group(1), m.group(2).strip(), tree[m.group(1)])
    for m in re.finditer(r'id="(?:wipe|foot)-count"[^>]*>([^<]*)<', text):
        compare(path, text, m.start(), "incidents", m.group(1).strip(), tree["incidents"])
    for m in re.finditer(r"\b(\d+) (?:incidents in this|postmortems)", text):
        compare(path, text, m.start(), "incidents", m.group(1), tree["incidents"])

# The landing must link the release it claims to be.
index = (root / "site" / "index.html").read_text(encoding="utf-8")
if f"/releases/tag/v{tree['version']}\"" not in index:
    bad.append(f"site/index.html: no link to the v{tree['version']} release")

for b in bad:
    print("  " + b, file=sys.stderr)
sys.exit(1 if bad else 0)
PY
echo "ok html/llms.txt/PUBLIC-CUT literals"

echo "test-site-honesty: ok"
