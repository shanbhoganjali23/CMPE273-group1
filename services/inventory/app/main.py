import pathlib

from fastapi import Header, Request

from agentmesh_common import idempotency
from agentmesh_common.app import create_app
from agentmesh_common.errors import ApiError

from . import service
from .schemas import Release, ReservationRequest

app = create_app("inventory-service", migrations_dir=pathlib.Path(__file__).parent.parent / "migrations",
                 lock_key=7101, db_url_env="INVENTORY_DATABASE_URL")


_unwrap = idempotency.unwrap


@app.post("/internal/reservations")
def create_reservation(body: ReservationRequest, request: Request, idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    return _unwrap(*idempotency.run(request.app.state.db, "reserve", idempotency_key, body.model_dump(),
                                    lambda cur: service.reserve(cur, body)))


@app.get("/internal/reservations/{orderId}")
def read_reservation(orderId: str, request: Request, reservationGeneration: int):
    if reservationGeneration < 0:
        raise ApiError.bad_request("reservationGeneration must be >= 0")
    return service.get_reservation(request.app.state.db, orderId, reservationGeneration)


@app.post("/internal/reservations/{orderId}/release")
def release_reservation(orderId: str, body: Release, request: Request, idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    return _unwrap(*idempotency.run(request.app.state.db, f"release:{orderId}", idempotency_key, body.model_dump(),
                                    lambda cur: service.release(cur, orderId, body.reservationGeneration)))


# --- Extensions (docs/contract-extensions.md): read-only stock views used for verification and the dashboard
@app.get("/internal/stock")
def list_stock(request: Request):
    return service.stock_view(request.app.state.db)


@app.get("/internal/stock/{itemId}")
def get_stock(itemId: str, request: Request):
    rows = service.stock_view(request.app.state.db, itemId)
    if not rows:
        raise ApiError.not_found("Unknown item.")
    return rows[0]


@app.get("/internal/orders/{orderId}/reservations")
def order_reservations(orderId: str, request: Request):
    return service.order_reservations(request.app.state.db, orderId)


@app.post("/internal/admin/reset")
def reset(request: Request):
    service.reset(request.app.state.db)
    return {"status": "RESET"}
