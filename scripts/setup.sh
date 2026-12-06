#!/usr/bin/env bash
# Create the Python virtual environment and install pinned dependencies.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
[ -f .env ] || touch .env   # local settings and keys; never committed (see core/config.py)
echo "✓ .venv ready"
