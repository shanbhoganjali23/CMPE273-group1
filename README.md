# AgentMesh: Distributed AI Incident Detection and Response Platform

**CMPE 273 Final Project · San José State University**

Anjali Nagaraj Shanbhog, Samarth Manjunatha, Shruthi Katta, and Supritha Mallaradhya

## Abstract

AgentMesh is an AI-assisted incident response platform demonstrated on a distributed order-processing application. It monitors payment errors, queue backlogs, and service readiness. When it detects an incident, it combines operational evidence with a dependency graph that follows the order across HTTP and RabbitMQ. The system explains the likely cause, recommends a recovery action from a predefined catalogue when the evidence supports one, and asks an authorized operator to approve it. It verifies the outcome before closing the incident. An optional notifier sends payment failure and verified recovery updates to the on-call operator and the affected customer.

## Try AgentMesh

[Open AgentMesh on Azure](https://web.happypond-28d3659b.northcentralus.azurecontainerapps.io/)

| Entry point | What to try |
| --- | --- |
| [Public sample workspace](https://web.happypond-28d3659b.northcentralus.azurecontainerapps.io/demo) | Explore a sample payment incident, its trace, and the recovery timeline without signing in. The workspace uses sample data and does not change the deployed services. |
| [Operations dashboard](https://web.happypond-28d3659b.northcentralus.azurecontainerapps.io/login) | Sign in with an eligible SJSU Google account to inspect the deployed system. Viewers can inspect orders, traces, and incidents. Allowlisted approvers can run fault simulations and approve recovery actions. |

## Business Value

- **Give the on-call operator a starting point.** The incident page brings the affected order, failing service, trace, and supporting evidence together so the operator can see where to investigate.
- **Verify the recovery before calling it complete.** The operator reviews the proposed action, and the payment recovery workflow checks the order, payment, and inventory afterward.
- **Keep the customer informed.** Payment failure notices explain that the order is being worked on, and customers receive a confirmation when the system verifies that the order is complete.

## Project Challenge

An order can enter the system over HTTP and fail later when a Worker consumes a RabbitMQ message. The key challenge is connecting that later failure to the original order. Order writes OpenTelemetry's W3C trace context into the message, and Worker extracts it before starting its consumer span. Analysis builds a dependency graph from recorded span parentage. When context is missing, it can associate spans by event ID and marks the graph partial, making the gap visible.

## System Architecture

AgentMesh runs six Python/FastAPI services. The React dashboard reaches Control through nginx. Each service owns a PostgreSQL database and role. Order and Worker exchange work through RabbitMQ, while direct service calls use HTTP.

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
    Analysis -->|"Graph and evidence"| Provider["AI provider"]
    Provider -->|"Probable cause, evidence, uncertainty, suggested action"| Analysis
    Analysis -->|"Return validated diagnosis"| Detector
    Detector -->|"Show proposed action"| Operator["Operator / dashboard"]
    Operator -->|"Approve and execute"| Recovery["Control recovery workflow"]
    Recovery -->|"Check order, payment, and inventory"| Verified["Resolve after verification"]
```

## Walk Through a Payment Failure

Run the full workflow on a disposable stack with an approver account. The [runbook](docs/runbook.md#3-demo-script-about-5-minutes) also covers payment timeouts, paused Workers, provider failures, and service outages.

1. Place a healthy order and open its trace. Follow it through inventory reservation, RabbitMQ, the Worker, and Payment.
2. Under **Failure simulation**, apply a Payment service error and place a new order. The Worker makes three bounded attempts before the order fails and the message goes to the dead-letter queue.
3. Open the incident and inspect the failed span, supporting evidence, diagnosis, and proposed action.
4. Approve **Clear payment fault and retry order**. Follow the audit trail and check that the order completes and the incident resolves after verification.
5. To show the email workflow, start the [optional SMTP notifier](docs/runbook.md#payment-failure-email-demo) before placing the failing order. The on-call operator receives incident evidence and a dashboard link. The customer receives a plain-language update, then confirmation after recovery is verified. The notifier runs as a separate process with viewer access.

## Evaluation Results

The team ran a controlled payment-error trial with five orders per condition. The experiment kept message and event correlation available while varying whether the RabbitMQ message carried trace context.

| Measured outcome | Context missing | Context preserved |
| --- | ---: | ---: |
| Complete dependency graphs | 0/5 | 5/5 |
| Recorded path from Order to the failed Payment span | 0/5 | 5/5 |
| Mean disconnected components using parent edges | 2 | 1 |

The [archived results](evaluation/results/latest.md) and [evaluation runner](evaluation/run_evaluation.py) are included in the repository. The trial measures trace reconstruction in one controlled scenario. The [end-to-end suite](tests/e2e/) covers recovery and failure scenarios. The [notifier tests](tests/unit/test_incident_notifier.py) cover both audiences, delivery retries, and suppression of stale notices.

## Run with Docker Compose

With Docker and Compose installed, run from the repository root:

```bash
cp .env.example .env
docker compose up --build -d --wait
```

Open [http://localhost:8080](http://localhost:8080). The development-only sign-ins from `.env.example` are `operator / operator123` (approver) and `viewer / viewer123` (viewer).

From the repository root, run the gateway smoke test against the Compose stack:

```bash
python3 scripts/smoke_test.py http://localhost:8080
```

Use `--drill` on a disposable stack to exercise failure and recovery. The drill resets demo data.

## Technology Stack

| Layer | Technology and role |
| --- | --- |
| Dashboard | React and Vite, served by nginx, which proxies API requests to Control. |
| Services | Python 3.12 and FastAPI for Order, Inventory, Payment, Worker, Control, and Analysis. |
| Messaging and storage | RabbitMQ for work, retries, and dead-letter messages. PostgreSQL for service-owned state and the Order transactional outbox. |
| Tracing | OpenTelemetry and W3C Trace Context across HTTP and RabbitMQ. Analysis stores spans for graph reconstruction, with optional OTLP trace export to Datadog. |
| AI and recovery | The Analysis service validates evidence references and proposed catalogue actions. Control handles operator approval, execution, and verification. |
| Authentication | Google OpenID Connect with domain validation and viewer and approver roles. |
| Notification | A separate Python notifier uses SMTP for email delivery and SQLite to track delivery state. |
| Deployment | Docker Compose for Docker-based setup. Bicep for Azure Container Apps, Azure Container Registry, PostgreSQL Flexible Server, and Key Vault. |

## Documentation

| Area | Details |
| --- | --- |
| Reproduction and testing | [Runbook](docs/runbook.md) covers configuration, simulations, test commands, and troubleshooting. |
| Deployment and authentication | [Azure deployment](docs/azure-deployment.md) covers Azure Container Apps and Bicep. [Google sign-in](docs/auth-oauth.md) covers OpenID Connect, domain validation, and role assignment. |
| API contracts | [OpenAPI and JSON Schemas](contracts/) and [contract extensions](docs/contract-extensions.md). |
