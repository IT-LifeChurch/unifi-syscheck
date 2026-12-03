#!/usr/bin/env bash
# Run a full check now and send the reports (use to test Discord or email setup).
set -e
cd "$(dirname "$0")"
mkdir -p reports data
[ -O reports ] && [ -O data ] || sudo chown -R "$(id -u):$(id -g)" reports data
docker compose build -q
docker compose run --rm syscheck python -m syscheck run
