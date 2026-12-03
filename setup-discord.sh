#!/usr/bin/env bash
# Asks for the Discord webhook link(s) and saves them in .env (no editor needed).
set -e
cd "$(dirname "$0")"
touch .env && chmod 600 .env
ask() {  # ask VAR "question"
  local cur; cur=$(grep -E "^$1=" .env | tail -1 | cut -d= -f2-)
  read -r -p "$2${cur:+ [keep current: press Enter]}: " val
  val=${val:-$cur}
  sed -i "/^$1=/d" .env
  echo "$1=$val" >> .env
}
ask DISCORD_WEBHOOK_FULL "Webhook link for the FULL report channel"
ask DISCORD_WEBHOOK_SUMMARY "Webhook link for the ROUTE summary channel (Enter = same channel)"
echo "Saved. Send a test now with: ./send-now.sh"
