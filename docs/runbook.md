# Runbook

## 1. Run with Docker Compose (recommended)
```bash
cp .env.example .env
docker compose up --build
```
- Dashboard `http://localhost:8080` (nginx; proxies `/api` to the control service). Logins: `operator/operator123` (approver), `viewer/viewer123`.
- RabbitMQ management `http://localhost:15672` (user/password from `.env`). Service ports are bound to 127.0.0.1 only (order 8081, inventory 8082, payment 8083, worker 8084, analysis 8001, control 8002).
- Databases and schemas are created automatically (`infra/postgres/init-databases.sh`, then SQL migrations at each service start). Data persists in the `postgres-data` and `rabbitmq-data` volumes; `docker compose down -v` wipes them.
- Reset demo data without wiping volumes: `scripts/reset-demo.sh` (or the button on **Failure simulation**). Seed healthy orders: `scripts/seed-demo.sh`.

## 2. Run without Docker
Needs PostgreSQL 16 and RabbitMQ 3.13 running locally, six databases (`orderdb inventorydb paymentdb workerdb controldb analysisdb`) and a role that can create tables in them
(defaults in `scripts/local-env.sh`, override `PG_BASE`/`RABBITMQ_URL`).
```bash
pip install -e libs/agentmesh_common
scripts/run-local.sh start      # stop | status | start-one <svc> | stop-one <svc>
cd frontend && npm install && npm run dev     # http://localhost:5173, proxies /api to :8002
```

## 3. Demo script (about 5 minutes)
1. **Orders** → place an order: COMPLETED in about a second. **Traces** → open its trace: one connected graph across order → broker → worker → payment.
2. **Failure simulation** → Payment service: `error` → Apply. Place an order. It is retried 3 times (1 s, 5 s delays), dead-lettered and FAILED, stock released.
3. **Incidents** opens an incident automatically: evidence snapshot, dependency graph with the failing payment span, AI diagnosis, recommended action.
4. Sign in as *viewer* in another window to show approvers-only buttons. As *operator*: **Approve & execute**. Watch the audit steps, independent verification, and RESOLVED.
5. Variants: payment `latency` 5000 (unknown outcome → reconciliation without double charge); **Pause consumer** (backlog incident → resume); **AI provider failure** (explicit "diagnosis unavailable", re-run); `scripts/demo-service-down.sh` (service outage incident).
6. Evidence for the report: `python evaluation/run_evaluation.py` (missing vs preserved trace context) → `evaluation/results/latest.md`.

To demo a second blocker, create a payment failure and wait for the order to fail. Pause the Worker before approving the payment recovery. The payment incident shows the Worker blocker while the retry is waiting and links to the backlog incident for the same order once it opens. Use that incident’s usual approval to resume the Worker. If it resumes before payment verification times out, both workflows can verify the order’s completion.

### Payment failure email demo

Run the optional notifier beside the existing local stack. It uses a **viewer** account to read incident, order, and action state. Keep the operator session in the dashboard for the recovery decision. Use a fresh local demo or finish any previous payment-error incident so the next drill opens its own incident.

1. Start a local mail catcher. Its SMTP and inbox ports are bound to localhost. [Mailpit Docker documentation](https://mailpit.axllent.org/docs/install/docker/)

   ```sh
   docker run --rm --name agentmesh-mailpit -p 127.0.0.1:1025:1025 -p 127.0.0.1:8025:8025 axllent/mailpit
   ```

2. In a second terminal, start the notifier **before** placing the demo order. Enter the local viewer password at the prompt. Keep this process running. The default dashboard is `http://localhost:8080`.

   ```sh
   python3 scripts/incident_notifier.py run --on-call on-call@example.test --default-customer customer@example.test
   ```

3. In the dashboard, enable **Failure simulation → Payment service → error** and place a new order. The default customer inbox receives updates for eligible orders as they fail and recover.
4. Wait for the order to reach **FAILED**. Open [the local Mailpit inbox](http://localhost:8025) and confirm an initial email for each recipient. The on-call version includes an incident link, signal, and the diagnosis if it is ready.
5. As operator, click **Approve & execute** on the incident. After **RESOLVED** and **COMPLETED**, check Mailpit for the two resolution emails. View the notifier’s delivery states with `python3 scripts/incident_notifier.py status`.

For a different inbox on a specific order, register its full UUID before the notifier sends the initial email. This overrides the default. Omit `--default-customer` when only explicitly registered orders should receive customer emails.

```sh
python3 scripts/incident_notifier.py register ORDER_UUID customer@example.test
```

The notifier polls every two seconds and keeps its order mappings and deduplication state in `~/.agentmesh-notifier/notifier.sqlite3`. Use the same `--state-dir` before the subcommand in all terminals if you choose another directory. Restarting with the same state retains the original monitoring start time. Use a new state directory for a clean rehearsal or a different dashboard. An email marked **sent** was accepted by the mail catcher. A connection loss after SMTP acceptance can leave the send outcome uncertain, and a retry may redeliver the same message ID.

## 4. Tests
| Command | What it covers | Needs stack |
| --- | --- | --- |
| `pytest tests/contracts` | schemas/OpenAPI/examples (52 tests) | no |
| `pytest tests/unit/common`, `tests/unit/analysis`, `tests/unit/control` (separate invocations; each service package is named `app`) | tracing, idempotency, analysis validation/providers, auth, policy | no |
| `cd frontend && npm test` | graph layout/rendering, helpers | no |
| `cd tests/e2e && pytest` | full workflows over HTTP+RabbitMQ: normal flow, idempotency, failure→recovery, rejection, latency, consumer pause, duplicate messages, quarantine, AI failures, lost trace context, live contract conformance | yes |
| `E2E_STOP_CMD=... E2E_START_CMD=... pytest tests/e2e/test_resilience.py` | outage detection/auto-resolve, state survives restarts | yes + stop/start commands (see file docstring) |
| `python scripts/smoke_test.py <url> [--drill]` | deployment smoke test via the public gateway | yes |

## 5. Configuration (environment variables)
`AGENTMESH_API_TOKEN`, `AGENTMESH_SESSION_SECRET`, `AGENTMESH_USERS`, `*_DATABASE_URL`, `RABBITMQ_URL`, `*_BASE_URL`, `PAYMENT_READ_TIMEOUT_SECONDS` (4),
`PAYMENT_ERROR_THRESHOLD` (3), `PAYMENT_ERROR_WINDOW_SECONDS` (30), `LATENCY_P95_THRESHOLD_MS` (1500), `BACKLOG_SECONDS` (8), `DETECT_INTERVAL_SECONDS` (3),
`VERIFY_TIMEOUT_SECONDS` (60), `ANALYSIS_PROVIDER` (auto|rules|anthropic|groq), `ANTHROPIC_API_KEY`, `ANALYSIS_LLM_MODEL`, `GROQ_API_KEY`, `OTEL_EXPORTER_OTLP_ENDPOINT` (optional, e.g. Jaeger), `LOG_LEVEL`.

To make Groq available locally, set `ANALYSIS_PROVIDER=groq` and `GROQ_API_KEY` in your ignored `.env`. On Azure, set the same runtime variables on `analysis-service`. The setting `auto` makes Groq available first when its key is set, then Anthropic if only its key is configured. Explicit `rules` makes only deterministic diagnosis available.

Deploy the updated Analysis service, Control service, and dashboard. After signing in as an approver, open `/settings/analysis` directly and switch on **Use AI for diagnosis**. Rules are the initial mode even if an LLM key is configured. The setting applies across the deployment, persists across restarts, and is kept when resetting demo data. Switch it off to return to rules. To compare providers on the same incident, use **Re-run analysis** before resolving the incident and inspect the displayed model.

Groq receives a compact trace graph and evidence summaries. For long traces, Analysis sends an excerpt that prioritizes queue and processing evidence and the producer-to-consumer path. Each diagnosis makes at most one request with a 768-token completion cap. If the request fails, the dashboard reports the diagnosis as unavailable.

## 6. Troubleshooting
- *A service is not ready*: `docker compose logs <service>`; services wait for PostgreSQL/RabbitMQ and retry.
- *Order stays PENDING*: inventory unreachable; the order service reconciles every ~3 s once it is back.
- *No incident after a failure*: thresholds above; incidents for the same ongoing failure are correlated, a resolved incident is not reopened by old errors.
- *Graph PARTIAL*: read the listed gaps; spans arrive about half a second after the work, and a missing consumer span is reported after 3 s.
