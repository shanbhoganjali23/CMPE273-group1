# Contract extensions made during the implementation phase

Rule followed: contracts were only changed **additively**, every change is listed here, and both the JSON Schemas in `contracts/`
and the contract tests were updated. Live responses are validated against the schemas by `tests/e2e/test_contract_conformance.py`.
**These need acknowledgement from the owning members before merge** (M1 Order/Analysis, M2 Inventory/Payment/Worker, M3 Control, M4 Gateway).

## Changed (needs team sign-off)
| Where | Change | Reason |
| --- | --- | --- |
| `action-catalog.json`, `actionId` fields in `common.schema.json` (Target, ActionRequest, RecoveryAction, AnalysisRequest.allowedActionIds) and `diagnosis.schema.json` | `const CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER` became an enum with a second action `RESUME_WORKER_CONSUMER` (steps `CLEAR_WORKER_PAUSE`, `WAIT_FOR_QUEUE_DRAIN`, `VERIFY_BUSINESS_RESULT`). Still approval-gated, still at most one allowed action per incident. | The stopped-consumer scenario (Nov 26 plan) needs a recovery action. |
| `common.schema.json` `Order` | Optional `item`, `createdAt`, `updatedAt`, `lastError`, `activeTraceId` | Order detail includes the current outbound event’s trace when available. The original `traceId` still identifies order creation. |
| `common.schema.json` `Incident` | Optional `kind`, `correlationKey`, `alertCount`, `createdAt`, `updatedAt`, `resolvedAt`, `recoveryActions[]` | Dashboard incident list; alert correlation transparency. |
| `common.schema.json` `RecoveryAction` | Optional `createdAt`, `updatedAt`, `proposedBy`, `audit[]` | Execution audit shown to approvers. |
| `graph.schema.json` node | Optional `kind`, `status`, `startedAt`, `durationMs`, `errorCode`, `eventId` | Timeline, error highlighting and diagnosis from the graph. |
| Detection threshold | Payment errors: **3 in 30 s** (was proposed as 5) | One failed order produces exactly 3 attempts; configurable via `PAYMENT_ERROR_THRESHOLD`. |
| Payment error fault | Returns HTTP 503 `PAYMENT_FAULT_INJECTED` (retryable) and persists nothing | Keeps payment uniqueness per `orderId` intact while allowing bounded retries. |
| Worker payment timeout | 4 s read timeout (was 5 s) in the compose/Azure config, env `PAYMENT_READ_TIMEOUT_SECONDS` | Lets the 5 s latency preset reliably produce an *unknown* payment outcome. |

## New endpoints (not in the OpenAPI files)
| Service | Endpoint | Purpose |
| --- | --- | --- |
| order | `GET /orders`, `GET /orders/{id}/history`, `GET /internal/stats`, `PUT /internal/config/trace-propagation` (evaluation only), `POST /internal/admin/reset` | list/history/outbox stats; the propagation switch omits message `context` to measure its value |
| inventory | `GET /internal/stock[/{item}]`, `GET /internal/orders/{id}/reservations`, `POST /internal/admin/reset` | independent verification of stock |
| payment | `GET /internal/faults`, `GET /internal/stats`, `GET /internal/payments/{id}/audit`, `POST /internal/admin/reset` | detection metrics, uniqueness audit |
| worker | `GET /internal/faults`, `GET /internal/stats`, `POST /internal/admin/reset` | consumer/queue metrics |
| analysis | `POST /internal/spans`, `GET /traces`, `GET /traces/{traceId}/graph`, `PUT /internal/provider-fault`, `POST /internal/admin/reset` | span store, graph reconstruction, AI failure simulation |
| analysis | `GET/PUT /internal/analysis-mode` | read or update the persisted diagnosis mode using service authentication |
| control | `GET/PUT /settings/analysis` | read or switch the diagnosis mode as an approver |
| control | `GET /incidents/{id}/recovery-blocker` | read current paused-Worker evidence for a stalled payment recovery and link the matching backlog incident |
| all | `GET /internal/logs`, `GET /metrics`, `/health/live`, `/health/ready` | evidence collection, metrics |
| control | `POST /auth/login`, `GET /auth/config`, `GET /auth/google/start|callback`, `GET /auth/me`, `GET /platform/overview|catalog|stock`, `GET /simulations`, `POST /simulations/payment-fault|worker-pause|ai-provider-fault`, `POST /incidents/{id}/analysis`, `POST /admin/reset`, proxies `POST/GET /orders*`, `GET /traces*` | the dashboard's single, session-authenticated backend |

## Message envelope
Unchanged. Exception: with the evaluation switch off the producer omits `context`; the worker accepts such a message, records a trace-context gap,
and starts a new trace linked by `eventId` (a `MESSAGE_CORRELATION` edge and a PARTIAL graph).

## Authentication (resolves OQ07 for the implementation)
Service-to-service: shared bearer token `AGENTMESH_API_TOKEN` from the environment. Browser: `POST /auth/login` returns an HMAC-signed session token;
the approver identity recorded on approvals always comes from that token. The service token has no approver rights. Roles: `approver`, `viewer`.
Browser sign-in can also use Google (`GET /auth/google/start` → `GET /auth/google/callback`, `GET /auth/config`), which ends in the same
session token; the email validator and role mapping are described in [auth-oauth.md](auth-oauth.md).
