#!/bin/sh
set -eu
base=$(CDPATH='' cd -- "$(dirname "$0")" && pwd)
exec python3 -I - "$base" "$@" <<'PY'
import collections, hashlib, json, pathlib, sys
root=pathlib.Path(sys.argv[1])
def require(value, why):
    if not value: sys.exit(why)
def read(path):
    return json.loads(path.read_text(encoding="utf-8"))
path=root/"traces/benchmark.json"
require(hashlib.sha256(path.read_bytes()).hexdigest()=="5529f4569043b6f4b88b7a3814c6b6e7944b7485622834e6fbb0dfa88ab9d921", "Evidence changed. Review and repin the fixture.")
data=read(path)
actions=set("run sprint pass through shoot chase tackle switch".split())
target=data["expected"]
require(collections.Counter(target)=={a:6 for a in actions},"Unbalanced sample")
def score(label, moves):
    require(isinstance(moves,list) and len(moves)==48 and all(isinstance(m,str) and m in actions for m in moves), "Expected 48 legal actions in replay order")
    hits=collections.Counter(a for a,b in zip(target,moves) if a==b)
    print(label,sum(hits.values()),"/48", "pass",hits["pass"],"/6")
    return hits
for name, moves in data["predictions"].items():
    hits=score(name,moves)
    stats=data["balanced"][name]
    require(sum(hits.values())==stats["correct"] and all(stats["byAction"][a]==[hits[a],6] for a in actions),"Mismatch "+name)
    require(str(stats["correct"])+"/48" in (root/"sota.md").read_text(), "Missing benchmark in guide")
require(len(sys.argv)<=3,"Pass only one candidate file.")
if len(sys.argv)==3:
    hits=score("candidate",read(pathlib.Path(sys.argv[2])))
    require(sum(hits.values())>=data["balanced"]["tiny2"]["correct"] and min(hits[a] for a in actions)>0,"Below Tiny v2 agreement or missing action")
PY
