#!/bin/bash
# Roda a suite da telemetria universal (stdlib unittest). Nada de rede externa nem de GPU.
cd "$(dirname "$0")/../.." && exec python3 -m unittest discover -s tests/telemetry -p 'test_*.py' -v
