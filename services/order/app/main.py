import os
import pathlib

from fastapi import Header, Request

from agentmesh_common.app import create_app
from agentmesh_common.config import env_bool
from agentmesh_common.errors import ApiError

from .outbox import OutboxPublisher
from .schemas import Item, Outcome, PropagationConfig, Retry
from .service import OrderService


def start(app):
    svc = OrderService(app.state.db, app.state.client, app.state.settings)
    svc.propagate_context = env_bool("TRACE_PROPAGATION_ENABLED", True)
    app.state.orders = svc
    app.state.outbox = OutboxPublisher(app.state.db, svc, app.state.settings.rabbitmq_url)
    app.state.outbox.start()


def stop(app):
    app.state.outbox.stop()


app = create_app("order-service", migrations_dir=pathlib.Path(__file__).parent.parent / "migrations", lock_key=7100,
                 db_url_env="ORDER_DATABASE_URL", on_start=start, on_stop=stop,
                 ready_checks={"rabbitmq": lambda a: a.state.outbox.publisher.healthy()})


def svc(request: Request) -> OrderService:
    return request.app.state.orders


@app.post("/orders", status_code=202)
def create_order(body: Item, request: Request, idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    status, resp = svc(request).create(body, idempotency_key)
    return resp


@app.get("/orders")
def list_orders(request: Request, limit: int = 50, status: str | None = None):
    return svc(request).list(limit, status)


@app.get("/orders/{orderId}")
def get_order(orderId: str, request: Request):
    return svc(request).get(orderId)


@app.get("/orders/{orderId}/history")
def order_history(orderId: str, request: Request):
    return svc(request).history(orderId)


@app.post("/internal/orders/{orderId}/outcomes")
def post_outcome(orderId: str, body: Outcome, request: Request, idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    return svc(request).record_outcome(orderId, body, idempotency_key)[1]


@app.post("/internal/orders/{orderId}/retries", status_code=202)
def post_retry(orderId: str, body: Retry, request: Request, idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    return svc(request).retry(orderId, body, idempotency_key)[1]


# --- Extensions (docs/contract-extensions.md)
@app.get("/internal/stats")
def stats(request: Request):
    return svc(request).stats()


@app.put("/internal/config/trace-propagation")
def set_propagation(body: PropagationConfig, request: Request):
    """Evaluation-only switch: when disabled the outbox publisher omits the message `context`."""
    svc(request).propagate_context = body.enabled
    return {"enabled": body.enabled}


@app.post("/internal/admin/reset")
def reset(request: Request):
    svc(request).reset()
    return {"status": "RESET"}
