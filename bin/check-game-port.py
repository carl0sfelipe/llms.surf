"""Run with baseline.json migration.json evidence.json and target build ID."""
import json
import sys
from pathlib import Path
from lib_spec_library import port_failures

if __name__ == "__main__":
    if len(sys.argv) != 5:
        raise SystemExit(__doc__)
    failures = port_failures(*(json.loads(Path(p).read_text()) for p in sys.argv[1:4]), sys.argv[4])
    for failure in failures:
        print(failure)
    sys.exit(int(bool(failures)))
