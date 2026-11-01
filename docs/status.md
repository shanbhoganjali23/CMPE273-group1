# Implementation status

Legend: DONE = implemented and verified locally by an automated test; PARTIAL = implemented with a stated limit; NOT DONE.

## Requirements
| Requirement | Status | Evidence |
| --- | --- | --- |
| Normal order → services → broker → completion | DONE | `test_normal_order_completes_with_connected_trace` |
| Controlled failures: payment error, payment latency, paused consumer, service unavailable, AI-provider failure | DONE | `test_scenarios.py`, `test_resilience.py`, UI **Failure simulation** |
| Incident detection (unavailable, payment errors, latency, backlog) + correlation of repeated alerts | DONE | unique open incident per correlation key; `test_payment_failure_to_verified_recovery` (no reopen after recovery) |
| W3C traceparent/tracestate across RabbitMQ, producer/consumer spans (OpenTelemetry) | DONE | unit round-trip + e2e graph with PRODUCER→CONSUMER parent-child edge |
| Dependency graph reconstruction with explicit gaps | DONE | `graph.py`, PARTIAL graphs for lost context/missing consumer/unreachable peer |
| AI diagnosis: cause, evidence, uncertainty, action; timeout/invalid handling | DONE (rules provider verified) / PARTIAL (LLM provider) | `tests/unit/analysis`; Anthropic provider implemented but **not exercised** (no API key available) |
| Approval/rejection APIs, approver identity, versioning | DONE | e2e approval, rejection, duplicate-approval 409, viewer 403 |
| Recovery executes once, after approval; recorded attempts/audit | DONE | one live action per incident (DB unique index), compare-and-set claim, idempotent keys |
| Verify healthy processing before resolving | DONE | independent checks: order completed, one payment, stock consistent |
| Evaluation: missing vs preserved context | DONE | `evaluation/run_evaluation.py`, results in `evaluation/results/latest.md` |
| Bounded retries, timeouts, acks, DLQ, idempotent processing, duplicate delivery | DONE | e2e duplicate-message and retry tests |
| Dashboard: orders, health, queues, incidents, timeline, graph, diagnosis, approval, recovery, simulation | DONE (API/component level) | UI served and driven through its `/api` calls by `smoke_test.py --drill`; **not exercised in a real browser** here |
| Docker Compose single command, migrations, seed/reset, CI | DONE (files) / PARTIAL (verification) | compose/Dockerfiles written and statically checked; **Docker was not available in the build environment, so images and compose were never built or run** |
| Azure code: Bicep, deploy script, secrets, smoke test, workflows | DONE (files) | Bicep compiles; **never deployed** |
| Persistence across restarts | DONE | `test_state_survives_service_restarts` (process restarts; PostgreSQL persisted) |

## Ownership map (for contribution-based commits later; no commits were made)
- **M1**: `services/order`, `services/analysis`, `libs/agentmesh_common/{tracing,app,idempotency}.py`, `evaluation/`, `tests/unit/analysis`
- **M2**: `services/inventory`, `services/payment`, `services/worker`, `libs/agentmesh_common/{rabbit,db}.py`
- **M3**: `services/control`, `tests/unit/control`, recovery/resilience e2e tests
- **M4**: `frontend/`, `Dockerfile`, `docker-compose.yml`, `infra/`, `.github/`, `scripts/`, `tests/e2e/conftest.py`, docs

## Known limitations / outstanding
- Not run: Docker build/compose, real browser UI, Azure deployment, LLM provider. These need a machine with Docker/Azure access (CI job `e2e` runs the compose stack).
- Service-unavailable incidents resolve automatically after healthy readiness; restarting a service is not an automated action (outside the catalogue).
- Approved retry traces start a new trace under the control service (linked to the order by `orderId`), not under the original order trace.
- Retry queue uses per-message TTL (head-of-line blocking possible under load); acceptable for the demo.
- A single worker and a single control instance are assumed (documented in the Azure template).
- Contract extensions require acknowledgement from the other members (see `contract-extensions.md`). Open questions OQ03/OQ08/OQ09 in `decisions.md` remain open.
