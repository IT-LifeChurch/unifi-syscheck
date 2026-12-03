#!/usr/bin/env bash
# One-time: sign the Outlook account in so the Mac mini can send the reports.
set -e
cd "$(dirname "$0")"
mkdir -p data reports
chmod 700 data
docker compose build -q
docker compose run --rm syscheck python -m syscheck email-login
