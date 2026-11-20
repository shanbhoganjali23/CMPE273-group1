"""Payment business logic. Business uniqueness: exactly one payment per orderId, across keys and generations."""
import logging
import time
import uuid

from opentelemetry import trace

from agentmesh_common import idempotency, tracing
from agentmesh_common.errors import ApiError
from . import faults

log = logging.getLogger("agentmesh.payment")


def to_payment(r) -> dict:
    return {"orderId": str(r["order_id"]), "paymentId": str(r["payment_id"]), "status": r["status"]}


def record_event(db, order_id, outcome, duration_ms, code=None):
    db.run("INSERT INTO payment_events(order_id, outcome, duration_ms, error_code) VALUES (%s,%s,%s,%s)",
           (order_id, outcome, duration_ms, code))


def charge(db, req, idem_key):
    try:
        order_id = str(uuid.UUID(req.orderId))
    except ValueError:
        raise ApiError.bad_request("orderId must be a UUID")
    tracing.set_attrs(agentmesh__order_id=order_id)
    started = time.perf_counter()
    fault = faults.current()
    if fault["mode"] == "latency":
        time.sleep(fault["latencyMs"] / 1000.0)
    if fault["mode"] == "error":
        record_event(db, order_id, "ERROR", int((time.perf_counter() - started) * 1000), "PAYMENT_FAULT_INJECTED")
        log.error("payment processor failure injected for order %s", order_id, extra={"order_id": order_id})
        raise ApiError(503, "PAYMENT_FAULT_INJECTED", "Payment processor returned an error (controlled fault).", True)
    phash = idempotency.payload_hash({"orderId": order_id, "item": req.item.model_dump()})
    absorbed = {"dup": False}

    def handler(cur):
        cur.execute("INSERT INTO payments(order_id, payment_id, item_id, quantity, payload_hash, status) "
                    "VALUES (%s,%s,%s,%s,%s,'SUCCEEDED') ON CONFLICT (order_id) DO NOTHING RETURNING *",
                    (order_id, str(uuid.uuid4()), req.item.itemId, req.item.quantity, phash))
        row = cur.fetchone()
        if row is not None:
            log.info("payment %s succeeded for order %s", row["payment_id"], order_id, extra={"order_id": order_id})
            return 200, to_payment(row)
        cur.execute("SELECT * FROM payments WHERE order_id=%s", (order_id,))
        existing = cur.fetchone()
        if existing["payload_hash"].strip() != phash:
            raise ApiError.conflict("A payment for this order exists with a different item or quantity.",
                                    "PAYMENT_PAYLOAD_CONFLICT")
        absorbed["dup"] = True
        log.info("duplicate charge request absorbed for order %s", order_id, extra={"order_id": order_id})
        return 200, to_payment(existing)

    status, body = idempotency.run(db, "charge", idem_key, {"orderId": order_id, "item": req.item.model_dump()}, handler)
    duration = int((time.perf_counter() - started) * 1000)
    if status >= 400:
        record_event(db, order_id, "ERROR", duration, body.get("code"))
        raise ApiError(status, body["code"], body["message"], body["retryable"])
    record_event(db, order_id, "DUPLICATE" if absorbed["dup"] else "OK", duration)
    return body


def get_payment(db, order_id: str) -> dict:
    row = db.one("SELECT * FROM payments WHERE order_id=%s", (order_id,))
    if row is None:
        raise ApiError.not_found("No payment recorded for this order (an in-flight attempt may still exist).")
    return to_payment(row)


def audit(db, order_id: str) -> dict:
    n = db.one("SELECT count(*)::int AS n FROM payments WHERE order_id=%s AND status='SUCCEEDED'", (order_id,))["n"]
    ev = db.all("SELECT outcome, count(*)::int AS n FROM payment_events WHERE order_id=%s GROUP BY outcome", (order_id,))
    counts = {e["outcome"]: e["n"] for e in ev}
    return {"orderId": order_id, "successfulPayments": n, "duplicateRequestsAbsorbed": counts.get("DUPLICATE", 0),
            "errors": counts.get("ERROR", 0)}


def stats(db, window: int, since: str | None) -> dict:
    row = db.one("""
        WITH w AS (SELECT * FROM payment_events WHERE ts >= GREATEST(now() - make_interval(secs => %s),
                                                                     COALESCE(%s::timestamptz, '-infinity')))
        SELECT count(*)::int AS requests,
               count(*) FILTER (WHERE outcome='ERROR')::int AS errors,
               COALESCE(percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) FILTER (WHERE outcome<>'ERROR'), 0)::int AS p95,
               COALESCE(avg(duration_ms) FILTER (WHERE outcome<>'ERROR'), 0)::int AS avg_ms,
               count(*) FILTER (WHERE outcome<>'ERROR')::int AS ok
        FROM w""", (window, since))
    recent = db.all("""SELECT DISTINCT ON (order_id) order_id, ts FROM payment_events
                       WHERE outcome='ERROR' AND ts >= GREATEST(now() - make_interval(secs => %s), COALESCE(%s::timestamptz,'-infinity'))
                       ORDER BY order_id, ts DESC""", (window, since))
    recent.sort(key=lambda r: r["ts"], reverse=True)
    slow = db.all("""SELECT DISTINCT ON (order_id) order_id, ts FROM payment_events
                     WHERE outcome<>'ERROR' AND duration_ms >= 1500 AND ts >= GREATEST(now() - make_interval(secs => %s), COALESCE(%s::timestamptz,'-infinity'))
                     ORDER BY order_id, ts DESC""", (window, since))
    slow.sort(key=lambda r: r["ts"], reverse=True)
    return {"windowSeconds": window, "requests": row["requests"], "errors": row["errors"], "successes": row["ok"],
            "p95LatencyMs": row["p95"], "avgLatencyMs": row["avg_ms"],
            "recentErrorOrderIds": [str(r["order_id"]) for r in recent[:5]],
            "recentSlowOrderIds": [str(r["order_id"]) for r in slow[:5]], "fault": faults.view()}


def reset(db):
    with db.tx() as cur:
        cur.execute("DELETE FROM payments")
        cur.execute("DELETE FROM payment_events")
        cur.execute("DELETE FROM idempotency")
    faults.set_fault("none", 1, None)
