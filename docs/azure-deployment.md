# Azure deployment (code and configuration only; nothing has been deployed)

Local development never depends on Azure. The same container images run in both places; everything Azure-specific lives in `infra/azure/` and the two GitHub workflows.

## Architecture
```
Internet ──HTTPS──▶ web (nginx + dashboard)  [Container App, external ingress]
                      └─ /api ─▶ control-service ─▶ order / inventory / payment / worker / analysis  [internal ingress, port 8080]
RabbitMQ  [Container App, internal TCP :5672, Azure Files volume]      PostgreSQL Flexible Server (6 databases, 6 roles, TLS)
Azure Container Registry (images)   Key Vault (secrets, RBAC)   User-assigned managed identity (AcrPull + Key Vault Secrets User)
Log Analytics (container logs)      Storage account + file share (RabbitMQ data)
```
Services find each other through the Container Apps environment DNS (`http://order-service` etc.). Secrets are Key Vault references resolved with the managed
identity; no secret is stored in a template, image, or repository. Every container runs one replica (worker consumer, outbox publisher and detector are singletons).

## Files
| File | Purpose |
| --- | --- |
| `infra/azure/main.bicep`, `modules/containerapp.bicep` | All Azure resources (validated with `bicep build`) |
| `infra/azure/deploy.sh` | Two-phase deployment: infra → build/push images in ACR → create DB roles → apps → smoke test |
| `infra/azure/init-db-roles.sh` | Least-privilege role per service database |
| `infra/azure/teardown.sh` | Deletes the resource group |
| `infra/azure/.env.azure.example` | Optional overrides (no secrets) |
| `.github/workflows/deploy-azure.yml` | Manual OIDC deployment + public-URL smoke test (never runs on push) |
| `scripts/smoke_test.py` | Public URL checks, optional full failure drill |

## Deploy
Prerequisites: Azure subscription, `az login`, `psql`, `openssl`, `python3`.
```bash
export RESOURCE_GROUP=agentmesh-rg LOCATION=westus3
./infra/azure/deploy.sh          # prints the public URL and runs the smoke test
```
Secrets are generated once into `infra/azure/.secrets.env` (git-ignored; keep it, re-deploys reuse it) and stored in Key Vault. The operator password is in that file.
Optional LLM diagnosis: `export ANTHROPIC_API_KEY=...` before deploying (otherwise the built-in rules analyser runs).

Verify any time: `python scripts/smoke_test.py https://<fqdn>` (add `--drill` for the full incident drill; it resets demo data).

GitHub Actions: create an Entra app with a federated credential for the repo, set variables `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` and an `azure` environment, then run *Deploy to Azure (manual)*.

## Security notes
- The browser only reaches `web`; internal services have no public ingress. `/api` is authenticated by session tokens; internal calls use the shared service token from Key Vault.
- PostgreSQL allows only Azure-internal access (plus a temporary rule for your IP while roles are created, removed on exit). For production use private networking.
- Change the generated demo users in `.secrets.env`/Key Vault `users` if the URL is public beyond the demo.

## Known limits / cost
- Burstable PostgreSQL B1ms, 0.25 vCPU containers, single replicas: demo sizing, not HA. Rough cost is tens of USD per month while running; run `teardown.sh` afterwards.
- RabbitMQ on Azure Files (SMB) is acceptable for a demo; use a managed broker/VM disk for production.
- The Bicep and scripts were compiled/syntax-checked locally but **not executed against a subscription**; expect to fix region/quota issues on the first real run.
