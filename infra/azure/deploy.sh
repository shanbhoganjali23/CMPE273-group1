#!/usr/bin/env bash
# Deploy AgentMesh to Azure Container Apps. NOT run automatically; review docs/azure-deployment.md first.
# Requires: Azure CLI (logged in: az login), psql client, openssl, python3.
#   RESOURCE_GROUP=agentmesh-rg LOCATION=westus3 ./infra/azure/deploy.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
RESOURCE_GROUP="${RESOURCE_GROUP:-agentmesh-rg}"
LOCATION="${LOCATION:-westus3}"
PREFIX="${PREFIX:-agentmesh}"
IMAGE_TAG="${IMAGE_TAG:-$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || date +%Y%m%d%H%M)}"
SECRETS_FILE="${SECRETS_FILE:-$ROOT/infra/azure/.secrets.env}"   # git-ignored; generated once, reused on re-deploys

gen() { openssl rand -hex 16; }
if [ ! -f "$SECRETS_FILE" ]; then
  umask 077
  cat >"$SECRETS_FILE" <<SECRETS
POSTGRES_ADMIN_PASSWORD=$(gen)
API_TOKEN=$(gen)$(gen)
SESSION_SECRET=$(gen)$(gen)
RABBITMQ_PASSWORD=$(gen)
OPERATOR_PASSWORD=$(gen)
VIEWER_PASSWORD=$(gen)
DB_ORDER=$(gen)
DB_INVENTORY=$(gen)
DB_PAYMENT=$(gen)
DB_WORKER=$(gen)
DB_CONTROL=$(gen)
DB_ANALYSIS=$(gen)
SECRETS
  echo "Generated secrets in $SECRETS_FILE (keep private; it is git-ignored)."
fi
# shellcheck disable=SC1090
. "$SECRETS_FILE"
USERS="operator:${OPERATOR_PASSWORD}:approver,viewer:${VIEWER_PASSWORD}:viewer"
DB_JSON="{\"order\":\"$DB_ORDER\",\"inventory\":\"$DB_INVENTORY\",\"payment\":\"$DB_PAYMENT\",\"worker\":\"$DB_WORKER\",\"control\":\"$DB_CONTROL\",\"analysis\":\"$DB_ANALYSIS\"}"

deploy() {  # $1 = deployApps (true|false)
  az deployment group create --resource-group "$RESOURCE_GROUP" --name "agentmesh-$1" \
    --template-file "$ROOT/infra/azure/main.bicep" --only-show-errors \
    --parameters prefix="$PREFIX" imageTag="$IMAGE_TAG" deployApps="$1" \
      postgresAdminPassword="$POSTGRES_ADMIN_PASSWORD" apiToken="$API_TOKEN" sessionSecret="$SESSION_SECRET" \
      rabbitmqPassword="$RABBITMQ_PASSWORD" users="$USERS" dbPasswords="$DB_JSON" \
      anthropicApiKey="${ANTHROPIC_API_KEY:-}" analysisProvider="${ANALYSIS_PROVIDER:-auto}" \
    --query properties.outputs -o json
}

echo "==> [1/6] Resource group $RESOURCE_GROUP ($LOCATION)"
az group create --name "$RESOURCE_GROUP" --location "$LOCATION" --only-show-errors -o none

echo "==> [2/6] Phase 1: registry, Key Vault, PostgreSQL, storage, Container Apps environment"
OUT1="$(deploy false)"
get() { echo "$1" | python3 -c "import sys,json;print(json.load(sys.stdin)['$2']['value'])"; }
ACR="$(get "$OUT1" acrName)"; PGSERVER="$(get "$OUT1" postgresServer)"; PGFQDN="$(get "$OUT1" postgresFqdn)"

if [ "${SKIP_BUILD:-0}" = "1" ]; then
  echo "==> [3/6] SKIP_BUILD=1, using images already pushed to $ACR, tag $IMAGE_TAG"
else
echo "==> [3/6] Build and push images in Azure Container Registry ($ACR), tag $IMAGE_TAG"
for svc in analysis inventory payment order worker control; do
  az acr build --registry "$ACR" --image "agentmesh/$svc:$IMAGE_TAG" --build-arg SERVICE="$svc" --file "$ROOT/Dockerfile" "$ROOT" --only-show-errors
done
az acr build --registry "$ACR" --image "agentmesh/web:$IMAGE_TAG" --file "$ROOT/frontend/Dockerfile" "$ROOT/frontend" --only-show-errors
fi

echo "==> [4/6] Create per-service database roles"
MYIP="$(curl -fsS https://api.ipify.org)"
az postgres flexible-server firewall-rule create -g "$RESOURCE_GROUP" --server-name "$PGSERVER" --name deploy-client \
  --start-ip-address "$MYIP" --end-ip-address "$MYIP" --only-show-errors -o none
trap 'az postgres flexible-server firewall-rule delete -g "$RESOURCE_GROUP" --server-name "$PGSERVER" --name deploy-client --yes --only-show-errors -o none || true' EXIT
PGHOST="$PGFQDN" PGUSER=pgadmin PGPASSWORD="$POSTGRES_ADMIN_PASSWORD" \
  ORDER_DB_PASSWORD="$DB_ORDER" INVENTORY_DB_PASSWORD="$DB_INVENTORY" PAYMENT_DB_PASSWORD="$DB_PAYMENT" \
  WORKER_DB_PASSWORD="$DB_WORKER" CONTROL_DB_PASSWORD="$DB_CONTROL" ANALYSIS_DB_PASSWORD="$DB_ANALYSIS" \
  "$ROOT/infra/azure/init-db-roles.sh"

echo "==> [5/6] Phase 2: RabbitMQ and application containers"
OUT2="$(deploy true)"
URL="$(get "$OUT2" webUrl)"
echo "$OUT2" >"$ROOT/infra/azure/.azure-outputs.json"

echo "==> [6/6] Smoke test"
SMOKE_USER=operator SMOKE_PASSWORD="$OPERATOR_PASSWORD" python3 "$ROOT/scripts/smoke_test.py" "$URL" || {
  echo "Smoke test failed; the apps may still be starting. Re-run: scripts/smoke_test.py $URL"; exit 1; }
echo
echo "AgentMesh is live: $URL"
echo "Operator login: operator / (OPERATOR_PASSWORD in $SECRETS_FILE)"
