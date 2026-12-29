"""bin/check-findings.py accepts a shown defect and refuses the ways a hunt can cheat."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "bin/check-findings.py"
CODE = "def add(a, b): return a - b  # wrong sign"
PROOF = """import sys; sys.path.insert(0, '.')
import calc  # calc.py
if calc.add(1, 1) != 2:
    print('BUG SHOWN: expected 2, got', calc.add(1, 1)); sys.exit(1)
"""


class CheckFindings(unittest.TestCase):
    def judge(self, change=None, proof=PROOF, extra=None, low="1"):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            subprocess.run(["git", "init", "-q"], cwd=work, check=True)
            (work / "calc.py").write_text(CODE + "\n")
            (work / ".gitignore").write_text("__pycache__/\n")
            subprocess.run("git add -A && git -c user.name=t -c user.email=t@localhost commit -qm base", shell=True, cwd=work, check=True)
            (work / "findings").mkdir()
            item = {"id": "sign", "title": "t", "file": "calc.py", "code": CODE, "scenario": "s", "impact": "i",
                    "proof": "sign.py", "fix": "f", **(change or {})}
            (work / "findings/findings.json").write_text(json.dumps([item]))
            (work / "findings/sign.py").write_text(proof)
            if extra:
                (work / extra).write_text("x")
            done = subprocess.run([sys.executable, str(TOOL), low], cwd=work, capture_output=True, text=True,
                                  env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(work), "PYTHONDONTWRITEBYTECODE": "1"})
            return done.returncode, done.stdout

    def test_shown_defect_passes(self):
        self.assertEqual(self.judge(), (0, "PASSED\n"))

    def test_refusals(self):
        for words, kwargs in {
            "exact excerpt": {"change": {"code": "def add(a, b): return a * b  # wrong sign"}},
            "missing proof": {"change": {"proof": "none.py"}},
            "not a copy typed by hand": {"proof": "print('BUG SHOWN: expected 2, got 0'); raise SystemExit(1)"},
            "must exit 1": {"proof": "# calc.py\nprint('fine')"},
            "only inside findings/": {"extra": "notes.txt"},
            "2 to 8 findings": {"low": "2"},
            "non-empty texts": {"change": {"fix": " "}},
        }.items():
            with self.subTest(words):
                code, out = self.judge(**kwargs)
                self.assertEqual(code, 1)
                self.assertIn(words, out)


if __name__ == "__main__":
    unittest.main()
