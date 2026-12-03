#!/usr/bin/env bash
# Update the code, rebuild, and print a full check without sending anything.
set -e
cd "$(dirname "$0")"
git pull --ff-only
mkdir -p reports data
[ -O reports ] && [ -O data ] || sudo chown -R "$(id -u):$(id -g)" reports data
docker compose build -q
docker compose run --rm syscheck python -m syscheck run --dry
