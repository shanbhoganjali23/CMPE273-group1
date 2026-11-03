#!/bin/sh
# Creates one database and one login role per service (least privilege: each role owns only its database).
# Runs once on first start of the postgres container. Passwords come from the environment.
set -e
create() {
  db="$1"; user="$2"; pass="$3"
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<SQL
CREATE ROLE ${user} LOGIN PASSWORD '${pass}';
CREATE DATABASE ${db} OWNER ${user};
REVOKE ALL ON DATABASE ${db} FROM PUBLIC;
SQL
}
create orderdb order_user "${ORDER_DB_PASSWORD}"
create inventorydb inventory_user "${INVENTORY_DB_PASSWORD}"
create paymentdb payment_user "${PAYMENT_DB_PASSWORD}"
create workerdb worker_user "${WORKER_DB_PASSWORD}"
create controldb control_user "${CONTROL_DB_PASSWORD}"
create analysisdb analysis_user "${ANALYSIS_DB_PASSWORD}"
