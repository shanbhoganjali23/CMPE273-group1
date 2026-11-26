#!/usr/bin/env bash
# Clears orders, reservations, payments, spans, queues, incidents and faults. Usage: scripts/reset-demo.sh [BASE_URL]
set -euo pipefail
BASE="${1:-${BASE_URL:-http://localhost:8080}}"
TOKEN=$(curl -fsS -X POST "$BASE/api/auth/login" -H 'Content-Type: application/json' \
  -d "{\"username\":\"${SMOKE_USER:-operator}\",\"password\":\"${SMOKE_PASSWORD:-operator123}\"}" | python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')
curl -fsS -X POST "$BASE/api/admin/reset" -H "Authorization: Bearer $TOKEN"; echo
