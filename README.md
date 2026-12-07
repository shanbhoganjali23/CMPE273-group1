# AgentMesh: Distributed AI Incident Detection and Response Platform

## Abstract

AgentMesh is a distributed AI-assisted incident detection and response platform for microservice-based applications. The system monitors independent services such as Order, Inventory, and Payment Services, detects failures, collects logs, metrics, and distributed traces, and uses an AI analysis service to identify probable root causes.

The platform supports both synchronous REST communication and asynchronous communication through a message broker. A central project challenge is maintaining causal trace information across asynchronous message boundaries. AgentMesh will inject and extract W3C Trace Context information, including `traceparent` and `tracestate`, within messages sent through Kafka or RabbitMQ. This enables the AI agent to reconstruct producer-consumer dependency graphs and analyze the complete causal path of an incident instead of relying on isolated service logs.

When an incident is detected, AgentMesh generates an evidence-based explanation and recommends a controlled recovery action, such as retrying a request, activating a circuit breaker, restarting a service, reprocessing a message, or rolling back a faulty deployment. Predefined policies will control automated actions, while high-risk actions will require human approval.

## Business Value

Failures in distributed systems can affect multiple services, and the root cause may occur in a different service or through an asynchronous message flow. Engineers often need to manually inspect logs, metrics, traces, and message queues, increasing recovery time and operational cost.

AgentMesh provides the following business value:

- Reduces the time required to detect and diagnose distributed-system incidents.
- Reconstructs the causal path of failures across REST calls and message brokers.
- Helps engineers distinguish root causes from secondary failures.
- Provides human-readable explanations instead of requiring manual log analysis.
- Recommends safe and repeatable recovery actions.
- Supports fault tolerance through retries, timeouts, circuit breakers, message reprocessing, and dead-letter queues.
- Improves observability by preserving trace context across asynchronous producer-consumer workflows.
- Reduces the risk of unsafe automated recovery through policy-based controls and human approval.
- Provides a foundation for reliable AI-assisted operations in distributed applications.

## System Architecture

### Order processing

```mermaid
flowchart LR
    Web["React dashboard / nginx"] -->|"/api"| Control["Control service"]
    Control -->|"Submit order"| Order["Order service"]
    Order -->|"Reserve stock over HTTP"| Inventory["Inventory service"]
    Order -->|"Save order state and outbox event together"| OrderDB[("Order PostgreSQL database")]
    OrderDB -->|"Read pending event"| Outbox["Outbox publisher<br/>within Order service"]
    Outbox -.->|"Publish order.created"| Rabbit["RabbitMQ<br/>agentmesh.orders exchange"]
    Rabbit -.->|"Route to orders.process"| Worker["Worker service"]
    Worker -->|"Charge over HTTP"| Payment["Payment service"]
    Worker -->|"Report processing outcome"| Order
```

### Distributed trace across RabbitMQ

```mermaid
sequenceDiagram
    participant C as Control service
    participant O as Order service
    participant R as RabbitMQ
    participant W as Worker service
    participant P as Payment service
    participant A as Analysis service
    C->>O: HTTP request with W3C trace context
    Note over O: Outbox publisher restores the context<br/>and records the producer span
    O->>R: Publish order.created with traceparent in the message
    R-->>W: Deliver message from orders.process
    Note over W: Consumer span keeps the trace ID<br/>and uses the producer span ID as its parent
    W->>P: HTTP charge request with trace context
    Note over O,P: OpenTelemetry records completed spans
    O-->>A: Export publish span
    W-->>A: Export consume and HTTP client spans
    P-->>A: Export Payment server span
    Note over A: Match parent span IDs to build the dependency graph
```

### Incident diagnosis and recovery

```mermaid
flowchart LR
    Signals["Payment metrics, queue state, service readiness"] -->|"Detect an incident"| Detector["Control service"]
    Detector -->|"Send incident evidence and allowed actions"| Analysis["Analysis service<br/>Trace graph and evidence validation"]
    Spans["Finished OpenTelemetry spans"] -->|"Store spans and build graph"| Analysis
    Spans -.->|"Optional OTLP export"| Datadog["Datadog"]
    Analysis -->|"Graph and evidence when AI is enabled"| Groq["Groq / GPT-OSS 20B"]
    Groq -->|"Probable cause, evidence, uncertainty, suggested action"| Analysis
    Analysis -->|"Return validated diagnosis"| Detector
    Detector -->|"Show proposed action"| Operator["Operator / dashboard"]
    Operator -->|"Approve and execute"| Recovery["Control recovery workflow"]
    Recovery -->|"Check order, payment, and inventory"| Verified["Resolve after verification"]
```

## Proposed Architecture

```mermaid
flowchart TD
    User["Client or Frontend"] --> Order["Order Service"]
    Order --> Inventory["Inventory Service"]
    Order --> Payment["Payment Service"]

    Order --> Broker["Kafka or RabbitMQ"]
    Broker --> Worker["Message Consumer or Worker"]

    Order --> OTel["OpenTelemetry Instrumentation"]
    Inventory --> OTel
    Payment --> OTel
    Worker --> OTel

    OTel --> Monitoring["Prometheus, Grafana, Logs, and Trace Store"]
    Monitoring --> Detection["Incident Detection and Correlation Engine"]

    Detection --> AI["AI Incident Analysis Service"]
    AI --> Graph["Asynchronous Dependency Graph"]
    AI --> Workflow["Policy-Based Response Workflow"]

    Workflow --> Order
    Workflow --> Inventory
    Workflow --> Payment
    Workflow --> Worker
```

For synchronous REST requests, OpenTelemetry propagates W3C Trace Context through HTTP headers. For asynchronous communication, the producer will inject the trace context into the message payload or message headers before publishing it to the broker. The consumer will extract this context when processing the message and continue the same trace.

This allows AgentMesh to connect the following sequence:

```text
Client request
    → Order Service
    → Broker message
    → Message Consumer
    → Inventory or Payment Service
    → Database operation
    → Error or timeout
```

The AI analysis service will use the correlated trace, logs, metrics, service dependencies, and message-processing history to identify the most probable cause of an incident.

## Technology (as implemented)

- **Services:** Python 3.12 and FastAPI (Order, Inventory, Payment, Worker, Analysis, Control). *Decision: Python was chosen for all services instead of the originally proposed Java/Spring Boot, so every service can be built, tested and run end to end in one toolchain. The earlier Java skeleton is preserved in `legacy/java-skeleton/`.*
- **Messaging:** RabbitMQ (topic exchange, work/retry/dead-letter queues, publisher confirms, manual acks)
- **Databases:** PostgreSQL, one database and one role per service, SQL migrations applied at start-up
- **Tracing:** OpenTelemetry SDK with W3C `traceparent`/`tracestate` injected into HTTP headers and into the message `context`
- **AI analysis:** built-in evidence and graph rules (offline), Anthropic, or Groq GPT-OSS 20B. All providers use the same diagnosis validator. See [provider setup](docs/runbook.md#5-configuration-environment-variables).
- **Dashboard:** React + Vite, served by nginx, which proxies `/api` to the Control service
- **Local:** Docker Compose. **Cloud:** Azure Container Apps + PostgreSQL Flexible Server + Key Vault + ACR (Bicep, in `infra/azure`)
- **Deferred stretch goals:** Redis, vector search, Kubernetes, automatic deployment rollback, Prometheus/Grafana servers (services already expose `/metrics`)

## Quick start (local, one command)

```bash
cp .env.example .env
docker compose up --build        # first build takes a few minutes
open http://localhost:8080       # sign in: operator / operator123  (approver) or viewer / viewer123
python scripts/smoke_test.py http://localhost:8080 --drill   # automated end-to-end drill (optional)
```

Without Docker see [docs/runbook.md](docs/runbook.md). Azure: [docs/azure-deployment.md](docs/azure-deployment.md).

## Documentation

| Document | Purpose |
| --- | --- |
| [docs/runbook.md](docs/runbook.md) | Run, demo script, tests, troubleshooting |
| [docs/azure-deployment.md](docs/azure-deployment.md) | Azure architecture, deployment, secrets, smoke test, teardown |
| [docs/auth-oauth.md](docs/auth-oauth.md) | Google sign-in for @sjsu.edu accounts: setup, email validator, roles, tests |
| [docs/status.md](docs/status.md) | Requirement-by-requirement status, ownership map, known limitations |
| [docs/contract-extensions.md](docs/contract-extensions.md) | Additive changes made to the shared contracts |
| [docs/architecture.md](docs/architecture.md), [docs/decisions.md](docs/decisions.md), [docs/contract-protocol.md](docs/contract-protocol.md) | Architecture, decisions, protocol |
| `contracts/` | OpenAPI and JSON Schemas (validated against live responses by `tests/e2e`) |

## Project Challenge: Causal Trace Propagation Across Message Brokers

Standard OpenTelemetry propagation works well for synchronous REST communication, but trace context can be lost when a request is converted into an asynchronous Kafka or RabbitMQ message. Without this context, the system may show separate logs for the producer and consumer without proving that they belong to the same transaction.

AgentMesh will address this challenge by:

1. Injecting W3C trace context into every relevant outgoing message.
2. Extracting the trace context when a consumer receives the message.
3. Continuing the trace across the producer, broker, consumer, and downstream services.
4. Recording message identifiers, parent-child relationships, timestamps, and processing status.
5. Building an asynchronous producer-consumer dependency graph.
6. Providing the correlated graph to the AI analysis service.
7. Using the complete causal chain to identify probable root causes and recommend recovery actions.

This ensures that AgentMesh analyzes distributed incidents using connected evidence across the entire system rather than analyzing each service log independently.

## Expected Demonstration

The demonstration will show a normal request passing through the Order, Inventory, and Payment Services. The team will then introduce a controlled failure, such as stopping a service, adding artificial latency, or preventing a message consumer from processing events.

AgentMesh will detect the failure, preserve and reconstruct the trace across the message broker, collect the relevant system information, generate an AI explanation of the probable cause, recommend a recovery action, and verify whether the system has returned to a healthy state.

## Project Goal

The goal of AgentMesh is to demonstrate how AI can assist with monitoring and incident response in distributed systems while maintaining reliability and safety through workflow-based control. The project combines microservices, event-driven architecture, causal distributed tracing, observability, fault tolerance, and AI-assisted root-cause analysis in a practical application.
