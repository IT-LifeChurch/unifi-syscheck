#!/usr/bin/env bash
# Print the raw uplink data behind each route trace (no passwords or keys).
cd "$(dirname "$0")"
docker compose build -q
docker compose run --rm syscheck python -m syscheck debug-routes
