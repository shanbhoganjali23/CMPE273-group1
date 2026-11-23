# Source this file: `. scripts/local-env.sh`. Environment for running services directly (no Docker).
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/.." && pwd)"
export PYTHONPATH="$ROOT/libs/agentmesh_common"
export AGENTMESH_API_TOKEN="${AGENTMESH_API_TOKEN:-dev-local-token}"
PG="${PG_BASE:-postgresql://agentmesh:agentmesh_local_password@localhost:5432}"
export ORDER_DATABASE_URL="$PG/orderdb" INVENTORY_DATABASE_URL="$PG/inventorydb" PAYMENT_DATABASE_URL="$PG/paymentdb"
export WORKER_DATABASE_URL="$PG/workerdb" CONTROL_DATABASE_URL="$PG/controldb" ANALYSIS_DATABASE_URL="$PG/analysisdb"
export RABBITMQ_URL="${RABBITMQ_URL:-amqp://guest:guest@localhost:5672/%2F}"
export ORDER_BASE_URL=http://localhost:8081 INVENTORY_BASE_URL=http://localhost:8082 PAYMENT_BASE_URL=http://localhost:8083
export WORKER_BASE_URL=http://localhost:8084 ANALYSIS_BASE_URL=http://localhost:8001 CONTROL_BASE_URL=http://localhost:8002
export PAYMENT_READ_TIMEOUT_SECONDS="${PAYMENT_READ_TIMEOUT_SECONDS:-4}"
export AGENTMESH_SESSION_SECRET="${AGENTMESH_SESSION_SECRET:-dev-session-secret}"
export AGENTMESH_USERS="${AGENTMESH_USERS:-operator:operator123:approver,viewer:viewer123:viewer}"
