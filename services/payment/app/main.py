import pathlib
import uuid

from fastapi import Header, Request

from agentmesh_common import idempotency
from agentmesh_common.app import create_app
from agentmesh_common.errors import ApiError

from . import faults, service
from .schemas import PaymentFault, PaymentRequest

app = create_app("payment-service", migrations_dir=pathlib.Path(__file__).parent.parent / "migrations",
                 lock_key=7103, db_url_env="PAYMENT_DATABASE_URL")


@app.post("/internal/payments")
def create_payment(body: PaymentRequest, request: Request, idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    idempotency.require_key(idempotency_key)
    return service.charge(request.app.state.db, body, idempotency_key)


@app.get("/internal/payments/{orderId}")
def read_payment(orderId: str, request: Request):
    try:
        oid = str(uuid.UUID(orderId))
    except ValueError:
        raise ApiError.bad_request("orderId must be a UUID")
    return service.get_payment(request.app.state.db, oid)


@app.put("/internal/faults")
def put_fault(body: PaymentFault, request: Request, idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    if body.mode == "latency" and body.latencyMs is None:
        raise ApiError.bad_request("latencyMs is required for latency mode")
    if body.mode != "latency" and body.latencyMs is not None:
        raise ApiError.bad_request("latencyMs is only allowed for latency mode")

    def handler(cur):
        faults.set_fault(body.mode, body.ttlSeconds, body.latencyMs)
        return 200, body.model_dump(exclude_none=True)

    status, resp = idempotency.run(request.app.state.db, "fault", idempotency_key, body.model_dump(), handler)
    return resp


# --- Extensions (docs/contract-extensions.md)
@app.get("/internal/faults")
def get_fault():
    return faults.view()


@app.get("/internal/stats")
def get_stats(request: Request, windowSeconds: int = 30, since: str | None = None):
    return service.stats(request.app.state.db, max(1, min(windowSeconds, 3600)), since)


@app.get("/internal/payments/{orderId}/audit")
def get_audit(orderId: str, request: Request):
    return service.audit(request.app.state.db, orderId)


@app.post("/internal/admin/reset")
def reset(request: Request):
    service.reset(request.app.state.db)
    return {"status": "RESET"}
