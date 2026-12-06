#!/usr/bin/env bash
# Start the local stack (chat, code host, tracker, wiki). STACK_COMPOSE_FILE and STACK_PROJECT come from .env.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
export DOCKER_DEFAULT_PLATFORM=linux/amd64
COMPOSE="docker compose -p ${STACK_PROJECT:-coworker} -f $STACK_COMPOSE_FILE"
$COMPOSE up -d --wait
$COMPOSE ps --format "table {{.Service}}\t{{.Status}}"
