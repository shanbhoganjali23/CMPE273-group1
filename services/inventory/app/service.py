"""Inventory business logic: atomic stock mutation keyed by (orderId, reservationGeneration)."""
import logging
import uuid

from agentmesh_common.errors import ApiError

log = logging.getLogger("agentmesh.inventory")


def _uuid(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise ApiError.bad_request("orderId must be a UUID")


def to_reservation(r) -> dict:
    return {"orderId": str(r["order_id"]), "reservationGeneration": r["reservation_generation"],
            "item": {"itemId": r["item_id"], "quantity": r["quantity"]}, "status": r["status"], "version": r["version"]}


def reserve(cur, req) -> tuple[int, dict]:
    order_id = _uuid(req.orderId)
    gen, item = req.reservationGeneration, req.item
    cur.execute("SELECT * FROM reservations WHERE order_id=%s AND reservation_generation=%s FOR UPDATE", (order_id, gen))
    existing = cur.fetchone()
    if existing:
        if existing["item_id"] != item.itemId or existing["quantity"] != item.quantity:
            raise ApiError.conflict("Reservation generation already exists for a different item or quantity.")
        return 200, to_reservation(existing)
    cur.execute("SELECT quantity FROM stock WHERE item_id=%s FOR UPDATE", (item.itemId,))
    stock = cur.fetchone()
    if stock is None:
        raise ApiError.unprocessable(f"Unknown item {item.itemId}.", "UNKNOWN_ITEM")
    if stock["quantity"] < item.quantity:
        raise ApiError.conflict(f"Insufficient stock for {item.itemId}.", "INSUFFICIENT_STOCK")
    cur.execute("UPDATE stock SET quantity = quantity - %s WHERE item_id=%s", (item.quantity, item.itemId))
    cur.execute("INSERT INTO reservations(order_id, reservation_generation, item_id, quantity, status, version) "
                "VALUES (%s,%s,%s,%s,'RESERVED',0) RETURNING *", (order_id, gen, item.itemId, item.quantity))
    row = cur.fetchone()
    log.info("reserved %s x%s for order %s generation %s", item.itemId, item.quantity, order_id, gen,
             extra={"order_id": order_id})
    return 200, to_reservation(row)


def get_reservation(db, order_id: str, generation: int) -> dict:
    row = db.one("SELECT * FROM reservations WHERE order_id=%s AND reservation_generation=%s", (_uuid(order_id), generation))
    if row is None:
        raise ApiError.not_found("Reservation not found for that generation.")
    return to_reservation(row)


def release(cur, order_id: str, generation: int) -> tuple[int, dict]:
    oid = _uuid(order_id)
    cur.execute("SELECT * FROM reservations WHERE order_id=%s AND reservation_generation=%s FOR UPDATE", (oid, generation))
    row = cur.fetchone()
    if row is None:
        raise ApiError.not_found("Reservation not found for that generation.")
    if row["status"] == "RESERVED":
        cur.execute("UPDATE stock SET quantity = quantity + %s WHERE item_id=%s", (row["quantity"], row["item_id"]))
        cur.execute("UPDATE reservations SET status='RELEASED', version=version+1 WHERE order_id=%s "
                    "AND reservation_generation=%s RETURNING *", (oid, generation))
        row = cur.fetchone()
        log.info("released reservation for order %s generation %s", oid, generation, extra={"order_id": oid})
    return 200, to_reservation(row)


def stock_view(db, item_id: str | None = None) -> list[dict]:
    rows = db.all("""SELECT s.item_id, s.quantity, s.initial_quantity,
                            COALESCE(SUM(r.quantity) FILTER (WHERE r.status='RESERVED'),0)::int AS reserved
                     FROM stock s LEFT JOIN reservations r ON r.item_id = s.item_id
                     WHERE (%s::text IS NULL OR s.item_id=%s) GROUP BY s.item_id ORDER BY s.item_id""", (item_id, item_id))
    return [{"itemId": r["item_id"], "quantity": r["quantity"], "initialQuantity": r["initial_quantity"],
             "reservedQuantity": r["reserved"], "consistent": r["quantity"] + r["reserved"] == r["initial_quantity"]} for r in rows]


def order_reservations(db, order_id: str) -> list[dict]:
    rows = db.all("SELECT * FROM reservations WHERE order_id=%s ORDER BY reservation_generation", (_uuid(order_id),))
    return [to_reservation(r) for r in rows]


def reset(db):
    with db.tx() as cur:
        cur.execute("DELETE FROM reservations")
        cur.execute("UPDATE stock SET quantity = initial_quantity")
        cur.execute("DELETE FROM idempotency")
