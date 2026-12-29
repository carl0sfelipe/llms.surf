#!/bin/bash
# Copies the one library (core/telemetry) into the plugins: the plugin cache does not carry the repository.
set -euo pipefail
R="$(cd "$(dirname "$0")/../../.." && pwd)"
for d in "$R/adapters/claude-code/telemetry/plugin/scripts" "$R/adapters/opencode/telemetry" "$R/adapters/codex/telemetry"; do
  cp "$R/core/telemetry/llmsurf_telemetry.py" "$R/core/telemetry/schema.json" "$d/"
done
cp "$R/bin/llmsurf-emit" "$R/adapters/opencode/telemetry/emit.py"
