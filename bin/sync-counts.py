#!/usr/bin/env python3
"""Rewrite every count the public pages show from what the tree contains.

Two branches that each add a suite or an incident always conflict on these
lines. Take either side, run this, and the gates (bin/check-docs.sh and
tests/test-site-honesty.sh) still decide whether the result is right.

    python3 bin/sync-counts.py          # rewrite
    python3 bin/sync-counts.py --check  # exit 1 if something would change
"""
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def tree_counts():
    incidents = [p for p in (ROOT / "incidents").rglob("*.md")
                 if p.name != "README.md" and "uso" not in p.relative_to(ROOT / "incidents").parts[:-1]]
    # an adapter runs a model: adapters/systemd and adapters/codex have no runner.sh
    adapters = [p.name for p in (ROOT / "adapters").iterdir() if p.name == "stub" or (p / "runner.sh").is_file()]
    return {
        "incidents": len(incidents),
        "models": len(json.loads((ROOT / "model-registry.json").read_text(encoding="utf-8"))["models"]),
        "modes": len(list((ROOT / "core" / "modes").rglob("*.yaml"))),
        "adapters": len([a for a in adapters if a != "stub"]),
        "adaptersStub": adapters.count("stub"),
        "suites": len(list((ROOT / "tests").glob("test-*.sh"))),
        "version": (ROOT / "VERSION").read_text(encoding="utf-8").strip(),
    }


def rules(n):
    """(files, pattern, replacement) for each place a count is written by hand."""
    public = ["README.md", "docs/PUBLIC-CUT.md", "site/llms.txt"]
    pages = [str(p.relative_to(ROOT)) for p in sorted((ROOT / "site").glob("*.html"))]
    out = []
    for key in ("incidents", "models", "modes", "adapters", "adaptersStub", "suites"):
        out.append((["site/app.js"], rf"(?m)^(\s+{key}:\s*)\d+(,)", rf"\g<1>{n[key]}\2"))
        out.append((pages, rf'(data-stat="{key}"[^>]*>)\d+(<)', rf"\g<1>{n[key]}\2"))
    i = n["incidents"]
    out += [
        (pages, r'(id="(?:wipe|foot)-count"[^>]*>)\d+(<)', rf"\g<1>{i}\2"),
        (public + pages, r"\b\d+( incident postmortems| postmortems| incidents in this|"
                         r" failures that became permanent protections| in this cut)", rf"{i}\1"),
        (["README.md"], r"(incidents%E2%86%92mechanisms-)\d+(-orange)", rf"\g<1>{i}\2"),
        (["README.md"], r"(how the )\d+( in this cut)", rf"\g<1>{i}\2"),
        (["README.md"], r"(So are )\d+(\nothers)", rf"\g<1>{i - 2}\2"),
        (["README.md"], r"\d+( models in the registry)", rf"{n['models']}\1"),
        (["README.md"], r"\d+( modes, )\d+( adapters \+ stub, )\d+( test suites)",
         rf"{n['modes']}\g<1>{n['adapters']}\g<2>{n['suites']}\3"),
        (["site/llms.txt"], r"(- incidents: )\d+", rf"\g<1>{i}"),
        (["site/llms.txt"], r"(- models in registry: )\d+", rf"\g<1>{n['models']}"),
        (["site/llms.txt"], r"(- modes: )\d+", rf"\g<1>{n['modes']}"),
        (["site/llms.txt"], r"(- adapters: )\d+( \+ )\d+( stub)",
         rf"\g<1>{n['adapters']}\g<2>{n['adaptersStub']}\3"),
        (["site/llms.txt"], r"(- test suites: )\d+", rf"\g<1>{n['suites']}"),
        (["site/llms.txt"], r"(the )\d+( other modes)", rf"\g<1>{n['modes'] - 3}\2"),
    ]
    return out


def main():
    check = "--check" in sys.argv[1:]
    texts = {}
    for files, pattern, replacement in rules(tree_counts()):
        for name in files:
            path = ROOT / name
            if name not in texts:
                original = path.read_text(encoding="utf-8")
                texts[name] = [original, original]
            texts[name][1] = re.sub(pattern, replacement, texts[name][1])
    changed = [name for name, (before, after) in texts.items() if before != after]
    for name in changed:
        print(("would change " if check else "rewrote ") + name)
        if not check:
            (ROOT / name).write_text(texts[name][1], encoding="utf-8")
    return 1 if check and changed else 0


if __name__ == "__main__":
    sys.exit(main())
