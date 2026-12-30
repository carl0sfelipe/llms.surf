#!/bin/bash
# test-keep-going.sh — stopped work comes back once, only when it may. No network, no real account.
set -euo pipefail
python3 "$(dirname "$0")/test_keep_going.py"
