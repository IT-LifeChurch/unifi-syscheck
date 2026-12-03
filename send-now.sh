#!/usr/bin/env bash
# Run a full check now and actually send both emails (use to test email setup).
set -e
cd "$(dirname "$0")"
mkdir -p reports data
docker compose build -q
docker compose run --rm syscheck python -m syscheck run
