#!/usr/bin/env bash
# Start Mission Control + the @coworker listener on http://localhost:8000
# Everything it prints is also written to logs/run.log (readable by Claude and by you).
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p logs
exec > >(tee -a logs/run.log) 2>&1
echo "=== start $(date '+%F %T') ==="
exec .venv/bin/uvicorn handlers.web.app:app --host 127.0.0.1 --port 8000 --workers 1
