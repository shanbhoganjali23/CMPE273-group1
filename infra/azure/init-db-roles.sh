#!/usr/bin/env bash
# Creates one least-privilege login role per service and hands ownership of its database to that role.
# Idempotent. Expects PGHOST/PGUSER/PGPASSWORD (admin) and *_DB_PASSWORD variables (alphanumeric only).
set -euo pipefail
export PGSSLMODE=require
role() {
  local db="$1" user="$2" pass="$3"
  psql -v ON_ERROR_STOP=1 -d postgres <<SQL
DO \$\$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '${user}') THEN CREATE ROLE ${user} LOGIN PASSWORD '${pass}';
  ELSE ALTER ROLE ${user} PASSWORD '${pass}'; END IF;
END \$\$;
GRANT ${user} TO ${PGUSER};
ALTER DATABASE ${db} OWNER TO ${user};
REVOKE ALL ON DATABASE ${db} FROM PUBLIC;
SQL
  psql -v ON_ERROR_STOP=1 -d "$db" <<SQL
GRANT USAGE, CREATE ON SCHEMA public TO ${user};
SQL
}
role orderdb order_user "$ORDER_DB_PASSWORD"
role inventorydb inventory_user "$INVENTORY_DB_PASSWORD"
role paymentdb payment_user "$PAYMENT_DB_PASSWORD"
role workerdb worker_user "$WORKER_DB_PASSWORD"
role controldb control_user "$CONTROL_DB_PASSWORD"
role analysisdb analysis_user "$ANALYSIS_DB_PASSWORD"
echo "database roles ready"
