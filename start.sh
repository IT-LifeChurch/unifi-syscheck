#!/usr/bin/env bash
# Start (or restart) the always-on service: runs every Sunday 05:30 Pacific and survives reboots.
set -e
cd "$(dirname "$0")"
git pull --ff-only || true
mkdir -p reports data
[ -O reports ] && [ -O data ] || sudo chown -R "$(id -u):$(id -g)" reports data
docker compose up -d --build
sleep 3
docker compose logs --tail 5
