#!/usr/bin/env bash
# Deletes the whole resource group (all data is lost). Usage: RESOURCE_GROUP=agentmesh-rg ./infra/azure/teardown.sh
set -euo pipefail
RESOURCE_GROUP="${RESOURCE_GROUP:-agentmesh-rg}"
read -r -p "Delete resource group '$RESOURCE_GROUP' and everything in it? (type the name to confirm) " ans
[ "$ans" = "$RESOURCE_GROUP" ] && az group delete --name "$RESOURCE_GROUP" --yes --no-wait || echo "aborted"
