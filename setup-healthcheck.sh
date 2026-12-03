#!/usr/bin/env bash
# Saves the healthchecks.io ping URL in .env (outside monitor for "is the Mac mini alive?").
set -e
cd "$(dirname "$0")"
touch .env && chmod 600 .env
cur=$(grep -E "^HEALTHCHECK_URL=" .env | tail -1 | cut -d= -f2-)
read -r -p "healthchecks.io ping URL${cur:+ [Enter keeps current]}: " val
val=${val:-$cur}
sed -i "/^HEALTHCHECK_URL=/d" .env
echo "HEALTHCHECK_URL=$val" >> .env
echo "Saved. Apply with: ./start.sh"
