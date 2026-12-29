#!/bin/bash
# The universal telemetry (llmsurf.event.v1): schema, redaction, collector, adapters and export.
set -euo pipefail
bash "$(dirname "$0")/telemetry/run.sh"
