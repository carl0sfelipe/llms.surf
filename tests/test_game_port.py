import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class Port(unittest.TestCase):
    def test_gate(self):
        with tempfile.TemporaryDirectory() as folder:
            files = [Path(folder) / str(i) for i in range(3)]
            def check(expected, row, **changes):
                result = dict(target="new", ran=True, exit=0, covers=["eyes"])
                result.update(changes)
                for path, data in zip(files, [["eyes"], {"eyes": row}, {"test": result}]):
                    path.write_text(json.dumps(data))
                p = subprocess.run([sys.executable, "bin/check-game-port.py", *files, "new"],
                                   capture_output=True, text=True)
                self.assertEqual(p.returncode, expected, p.stderr)
                if expected:
                    self.assertIn("eyes", p.stdout)
            check(1, {})
            check(1, dict(status="retired"))
            check(0, dict(status="retired", owner_decision="remove", reference="ticket-1"))
            for status in ("kept", "replaced"):
                row = dict(status=status, proof="test")
                check(0, row)
                for changes in [dict(exit=1), dict(ran=False), dict(target="old"), dict(covers=[])]:
                    check(1, row, **changes)


if __name__ == "__main__":
    unittest.main()
