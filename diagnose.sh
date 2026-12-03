#!/usr/bin/env bash
# Show whether the Cloud Key accepts the API key. Prints status codes only, never the key.
cd "$(dirname "$0")"
set -a; source .env; set +a
echo "quote marks in .env: $(grep -c '"' .env)"
echo "key length: ${#UNIFI_NETWORK_API_KEY}"
for p in /proxy/network/integration/v1/info /proxy/network/integration/v1/sites /proxy/network/api/s/${UNIFI_NETWORK_SITE:-default}/stat/sysinfo; do
  code=$(curl -sk -o /dev/null -w "%{http_code}" -H "X-API-KEY: $UNIFI_NETWORK_API_KEY" "$UNIFI_NETWORK_URL$p")
  echo "$code  $p"
done
