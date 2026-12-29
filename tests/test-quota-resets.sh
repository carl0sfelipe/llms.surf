#!/bin/bash
# test-quota-resets.sh — plan quotas and banked resets, with no network and no real account.
set -euo pipefail
python3 "$(dirname "$0")/test_quota_resets.py"
