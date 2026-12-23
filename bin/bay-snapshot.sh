#!/bin/bash
# bay-snapshot.sh — write the bay as a folder of static files that any web host can serve.
#
#   bin/bay-snapshot.sh ATLAS OUT_DIR
#
# ATLAS is a file written by bin/world-atlas.py. The snapshot is a photograph: it does not follow new
# runs. It holds task names and lessons, so read the atlas before you show the folder to anyone.
set -euo pipefail
[ $# -eq 2 ] || { echo "usage: bin/bay-snapshot.sh ATLAS OUT_DIR" >&2; exit 2; }
WEB="$(cd "$(dirname "$0")/.." && pwd)/kernel/surf-bus/web"
[ ! -e "$2" ] || { echo "bay-snapshot: $2 already exists; choose a new folder" >&2; exit 1; }
mkdir -p "$2/bay/locales" "$2/vendor"
cp "$1" "$2/atlas.json"
cp "$WEB"/bay/*.js "$WEB"/bay/*.css "$2/bay/"
cp "$WEB"/bay/locales/*.js "$2/bay/locales/"
cp -r "$WEB/vendor/." "$2/vendor/"
python3 - "$WEB" "$2" <<'PY'
import base64, json, pathlib, shutil, sys
web, out = map(pathlib.Path, sys.argv[1:])
models = web / "bay" / "models"
pack = {p.relative_to(models).with_suffix("").as_posix(): base64.b64encode(p.read_bytes()).decode() for p in sorted(models.rglob("*.glb"))}
text = json.dumps(pack, separators=(",", ":"))
(out / "bay" / "kit.json").write_text(text)
for image in models.rglob("*.png"):
    target = out / "bay" / "models" / image.relative_to(models)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(image, target)
page = (web / "bay.html").read_text(encoding="utf-8")
(out / "index.html").write_text(page.replace("</title>", f'</title>\n<meta name="bay-kit" content="bay/kit.json" data-bytes="{len(text)}">', 1), encoding="utf-8")
PY
find "$2" -type f | wc -l
