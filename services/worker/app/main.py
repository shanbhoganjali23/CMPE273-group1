import pathlib
import time

from fastapi import Header, Request

from agentmesh_common import idempotency, rabbit
from agentmesh_common.app import create_app
from agentmesh_common.config import env_float
from agentmesh_common.errors import ApiError

from . import faults
from .consumer import OrderConsumer
from .schemas import WorkerFault


def start(app):
    app.state.consumer = OrderConsumer(app.state.db, app.state.client, app.state.settings,
                                       env_float("PAYMENT_READ_TIMEOUT_SECONDS", 4.0))
    app.state.consumer.start()


def stop(app):
    app.state.consumer.stop()


app = create_app("worker-service", migrations_dir=pathlib.Path(__file__).parent.parent / "migrations", lock_key=7104,
                 db_url_env="WORKER_DATABASE_URL", on_start=start, on_stop=stop,
                 ready_checks={"rabbitmq-consumer": lambda a: a.state.consumer.connected})


@app.get("/internal/failed-work/{orderId}")
def failed_work(orderId: str, request: Request):
    row = request.app.state.db.one("SELECT * FROM failed_work WHERE order_id=%s", (orderId,))
    if row is None:
        raise ApiError.not_found("No failed work recorded for this order.")
    return {"orderId": str(row["order_id"]), "eventId": str(row["event_id"]), "reservationGeneration": row["reservation_generation"],
            "attempt": row["attempt"], "state": row["state"], "lastErrorCode": row["last_error_code"]}


@app.put("/internal/faults")
def put_fault(body: WorkerFault, request: Request, idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    def handler(cur):
        faults.set_fault(body.mode, body.ttlSeconds)
        return 200, body.model_dump()

    return idempotency.run(request.app.state.db, "fault", idempotency_key, body.model_dump(), handler)[1]


# --- Extensions (docs/contract-extensions.md)
@app.get("/internal/faults")
def get_fault():
    return faults.view()


@app.get("/internal/stats")
def stats(request: Request):
    c = request.app.state.consumer
    try:
        queues = rabbit.queue_stats(request.app.state.settings.rabbitmq_url)
    except Exception:
        queues = None
    return {"connected": c.connected, "consuming": c.consuming, "inFlight": c.in_flight, "counters": c.counters,
            "fault": faults.view(), "queues": queues,
            "lastMessageAgeSeconds": None if c.last_message_at is None else int(time.time() - c.last_message_at)}


@app.post("/internal/admin/reset")
def reset(request: Request):
    with request.app.state.db.tx() as cur:
        for t in ("processing_attempts", "failed_work", "idempotency"):
            cur.execute(f"DELETE FROM {t}")
    faults.set_fault("none", 1)
    rabbit.purge_all(request.app.state.settings.rabbitmq_url)
    for k in request.app.state.consumer.counters:
        request.app.state.consumer.counters[k] = 0
    return {"status": "RESET"}
