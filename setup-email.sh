#!/usr/bin/env bash
# Asks for the Outlook email settings and saves them in .env (no editor needed).
set -e
cd "$(dirname "$0")"
touch .env && chmod 600 .env
ask() {  # ask VAR "question"
  local cur; cur=$(grep -E "^$1=" .env | tail -1 | cut -d= -f2-)
  read -r -p "$2${cur:+ [$cur]}: " val
  val=${val:-$cur}
  sed -i "/^$1=/d" .env
  echo "$1=$val" >> .env
}
ask GRAPH_TENANT_ID "Directory (tenant) ID"
ask GRAPH_CLIENT_ID "Application (client) ID"
ask SYSCHECK_EMAIL_TO "Who gets the FULL report (comma-separated emails)"
ask SYSCHECK_SUMMARY_EMAIL_TO "Who gets the SHORT route summary (comma-separated emails)"
echo "Saved. Next: ./email-login.sh"
