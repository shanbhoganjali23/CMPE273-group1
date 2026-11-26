#!/usr/bin/env bash
# Run the Python services directly on this machine (PostgreSQL + RabbitMQ must be reachable; see docs/runbook.md).
# Usage: scripts/run-local.sh start|stop|status|start-one <svc>|stop-one <svc>
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
. "$ROOT/scripts/local-env.sh"
LOGS="${LOG_DIR:-/tmp/agentmesh}"; mkdir -p "$LOGS"
declare -A PORTS=( [analysis]=8001 [inventory]=8082 [payment]=8083 [order]=8081 [worker]=8084 [control]=8002 )
ORDER=(analysis inventory payment order worker control)

start_one() {
  local name="$1" port="${PORTS[$1]}"
  (cd "$ROOT/services/$name" && setsid nohup python3 -m uvicorn app.main:app --host 0.0.0.0 --port "$port" \
     >"$LOGS/$name.log" 2>&1 </dev/null &)
}
stop_one() { pkill -f "uvicorn app.main:app --host 0.0.0.0 --port ${PORTS[$1]}\$" || true; }
wait_ready() {
  for _ in $(seq 1 60); do curl -fs "localhost:${PORTS[$1]}/health/ready" >/dev/null 2>&1 && { echo "$1 ready on :${PORTS[$1]}"; return 0; }; sleep 1; done
  echo "$1 NOT ready (see $LOGS/$1.log)"; return 1
}
case "${1:-start}" in
  start) for n in "${ORDER[@]}"; do start_one "$n"; done; for n in "${ORDER[@]}"; do wait_ready "$n"; done ;;
  stop) for n in "${ORDER[@]}"; do stop_one "$n"; done; echo stopped ;;
  start-one) start_one "$2"; wait_ready "$2" ;;
  stop-one) stop_one "$2"; sleep 1; echo "$2 stopped" ;;
  status) for n in "${ORDER[@]}"; do curl -fs "localhost:${PORTS[$n]}/health/ready" >/dev/null 2>&1 && echo "$n UP" || echo "$n DOWN"; done ;;
esac
