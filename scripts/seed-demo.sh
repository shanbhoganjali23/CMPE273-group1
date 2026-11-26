#!/usr/bin/env bash
# Seeds a few healthy orders so the dashboard has data. Usage: scripts/seed-demo.sh [BASE_URL] [COUNT]
set -euo pipefail
BASE="${1:-${BASE_URL:-http://localhost:8080}}"; COUNT="${2:-5}"
TOKEN=$(curl -fsS -X POST "$BASE/api/auth/login" -H 'Content-Type: application/json' \
  -d "{\"username\":\"${SMOKE_USER:-operator}\",\"password\":\"${SMOKE_PASSWORD:-operator123}\"}" | python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')
for i in $(seq 1 "$COUNT"); do
  ITEM=$([ $((i % 3)) -eq 0 ] && echo premium-item || echo demo-item)
  curl -fsS -X POST "$BASE/api/orders" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
    -H "Idempotency-Key: seed-$(date +%s%N)-$i" -d "{\"itemId\":\"$ITEM\",\"quantity\":$((1 + i % 3))}" | python3 -c 'import sys,json;o=json.load(sys.stdin);print("order",o["orderId"],o["status"])'
done
