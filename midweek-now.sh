#!/usr/bin/env bash
# Run the Wednesday check now: route card + port error growth, posted to Discord.
# Each run saves the error counts that the next run compares against.
set -e
cd "$(dirname "$0")"
git pull --ff-only
mkdir -p reports data
[ -O reports ] && [ -O data ] || sudo chown -R "$(id -u):$(id -g)" reports data
docker compose build -q
docker compose run --rm syscheck python -m syscheck midweek
