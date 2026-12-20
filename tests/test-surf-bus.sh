#!/bin/bash
# tests/test-surf-bus.sh — PRD v2.0 Phase 1 acceptance: event bus latency,
# world translation, X-ray, energy advice, zero-token QA tags, interventions.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT/kernel"
cargo test --release -p surf-bus --offline -q 2>&1 | grep -E "^test result: .* [1-9][0-9]* passed"
node --check "$REPO_ROOT/kernel/surf-bus/web/world.js"
echo "PASS test-surf-bus"
