#!/usr/bin/env bash
# Back to a clean demo: original seed data, fresh bot + tokens, fresh Mission Control state.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
export DOCKER_DEFAULT_PLATFORM=linux/amd64
COMPOSE="docker compose -p ${STACK_PROJECT:-coworker} -f $STACK_COMPOSE_FILE"
echo "▸ Wiping the local stack and restoring its seed data"
$COMPOSE down -v
$COMPOSE up -d --wait
echo "▸ Provisioning bot and tokens"
.venv/bin/python scripts/provision.py
echo "▸ Resetting Mission Control"
rm -f data/mission_control.db
if [ -f private/seed_demo.py ]; then .venv/bin/python private/seed_demo.py; fi
.venv/bin/python evals/smoke.py
echo "✓ Clean demo ready. Start the app with: ./scripts/run.sh"
