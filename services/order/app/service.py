"""Order business logic: creation with idempotency, reservation, transactional outbox, outcomes and approved retries."""
import json
import logging
import uuid

from opentelemetry.trace import SpanKind

from agentmesh_common import idempotency, tracing
from agentmesh_common.errors import ApiError
from agentmesh_common.timeutil import iso, now

log = logging.getLogger("agentmesh.order")
TERMINAL_RETRYABLE = ("FAILED", "REVIEW_REQUIRED")


def to_order(r, full: bool = True) -> dict:
    out = {"orderId": str(r["order_id"]), "status": r["status"], "traceId": r["trace_id"].strip(),
           "reservationGeneration": r["reservation_generation"], "attempt": r["attempt"], "version": r["version"]}
    if full:  # additive extension fields (docs/contract-extensions.md)
        out["item"] = {"itemId": r["item_id"], "quantity": r["quantity"]}
        out["createdAt"] = iso(r["created_at"])
        out["updatedAt"] = iso(r["updated_at"])
        if r.get("last_error"):
            out["lastError"] = r["last_error"]
    return out


def _uuid(value: str, field: str = "id") -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise ApiError.bad_request(f"{field} must be a UUID")


class OrderService:
    def __init__(self, db, client, settings):
        self.db, self.client, self.s = db, client, settings
        self.propagate_context = True

    # ---------- reads
    def get(self, order_id: str) -> dict:
        row = self.db.one("""
            SELECT o.*, e.origin_context->>'traceparent' AS active_traceparent
            FROM orders o LEFT JOIN outbox_events e ON e.event_id=o.current_event_id AND e.order_id=o.order_id
            WHERE o.order_id=%s
        """, (_uuid(order_id, "orderId"),))
        if row is None:
            raise ApiError.not_found("Order not found.")
        order = to_order(row)
        traceparent = row["active_traceparent"]
        if tracing.valid_traceparent(traceparent):
            order["activeTraceId"] = traceparent.split("-")[1]
        return order

    def list(self, limit: int = 50, status: str | None = None) -> list[dict]:
        rows = self.db.all("SELECT * FROM orders WHERE (%s::text IS NULL OR status=%s) ORDER BY created_at DESC LIMIT %s",
                           (status, status, max(1, min(limit, 200))))
        return [to_order(r) for r in rows]

    def history(self, order_id: str) -> dict:
        oid = _uuid(order_id, "orderId")
        self.get(oid)
        events = self.db.all("SELECT event_id, event, created_at, published_at, publish_attempts FROM outbox_events "
                             "WHERE order_id=%s ORDER BY created_at", (oid,))
        outcomes = self.db.all("SELECT * FROM order_outcomes WHERE order_id=%s ORDER BY created_at", (oid,))
        recov = self.db.all("SELECT * FROM recovery_attempts WHERE order_id=%s ORDER BY created_at", (oid,))
        return {
            "events": [{"eventId": str(e["event_id"]), "generation": e["event"]["reservationGeneration"],
                        "attempt": e["event"]["attempt"], "createdAt": iso(e["created_at"]),
                        "publishedAt": iso(e["published_at"]), "publishAttempts": e["publish_attempts"]} for e in events],
            "outcomes": [{"outcomeId": str(o["outcome_id"]), "eventId": str(o["event_id"]),
                          "generation": o["reservation_generation"], "attempt": o["attempt"], "result": o["result"],
                          "recordedAt": iso(o["created_at"])} for o in outcomes],
            "recoveries": [{"recoveryAttemptId": str(r["attempt_id"]), "fromGeneration": r["from_generation"],
                            "toGeneration": r["to_generation"], "resolution": r["resolution"],
                            "recordedAt": iso(r["created_at"])} for r in recov]}

    def stats(self) -> dict:
        rows = self.db.all("SELECT status, count(*)::int AS n FROM orders GROUP BY status")
        ob = self.db.one("SELECT count(*)::int AS pending, COALESCE(EXTRACT(EPOCH FROM now()-min(created_at)),0)::int AS oldest "
                         "FROM outbox_events WHERE published_at IS NULL")
        return {"ordersByStatus": {r["status"]: r["n"] for r in rows}, "outboxPending": ob["pending"],
                "outboxOldestSeconds": ob["oldest"], "tracePropagationEnabled": self.propagate_context}

    # ---------- create
    def create(self, item, key: str) -> tuple[int, dict]:
        key = idempotency.require_key(key)
        phash = idempotency.payload_hash(item.model_dump())
        with self.db.tx() as cur:
            idempotency.lock(cur, "order:create", key)
            cur.execute("SELECT * FROM orders WHERE client_key=%s", (key,))
            row = cur.fetchone()
            if row:
                if row["payload_hash"].strip() != phash:
                    raise ApiError.conflict("Idempotency-Key was reused with a different payload.", "IDEMPOTENCY_KEY_REUSED")
                order_id = str(row["order_id"])
            else:
                order_id = str(uuid.uuid4())
                trace_id = tracing.current_trace_id() or uuid.uuid4().hex
                cur.execute("INSERT INTO orders(order_id, client_key, payload_hash, item_id, quantity, status, trace_id, origin_context) "
                            "VALUES (%s,%s,%s,%s,%s,'PENDING',%s,%s)",
                            (order_id, key, phash, item.itemId, item.quantity, trace_id, json.dumps(tracing.inject())))
                log.info("order %s accepted", order_id, extra={"order_id": order_id})
        tracing.set_attrs(agentmesh__order_id=order_id)
        order = self.resume_pending(order_id)
        return 202, self._acceptance(order_id, order)

    def _acceptance(self, order_id: str, order: dict) -> dict:
        """The first response is stored and returned verbatim for every replay of the same key."""
        with self.db.tx() as cur:
            cur.execute("SELECT acceptance FROM orders WHERE order_id=%s FOR UPDATE", (order_id,))
            row = cur.fetchone()
            if row["acceptance"] is not None:
                return row["acceptance"]
            cur.execute("UPDATE orders SET acceptance=%s WHERE order_id=%s", (json.dumps(order), order_id))
            return order

    def resume_pending(self, order_id: str) -> dict:
        """Reserve stock for a PENDING order and write the outbox event atomically with the state change."""
        row = self.db.one("SELECT * FROM orders WHERE order_id=%s", (order_id,))
        if row["status"] != "PENDING":
            return to_order(row)
        gen = row["reservation_generation"]
        try:
            self.client.post(self.s.inventory_url, "/internal/reservations", op="inventory.reserve", peer="inventory-service",
                             key=f"reserve:{order_id}:{gen}",
                             json={"orderId": order_id, "reservationGeneration": gen,
                                   "item": {"itemId": row["item_id"], "quantity": row["quantity"]}})
        except ApiError as err:
            if err.status in (409, 422):  # definitive rejection: fail without publishing an event
                return self._fail_pending(order_id, err.code)
            log.warning("reservation for %s is ambiguous (%s); will reconcile", order_id, err.code,
                        extra={"order_id": order_id})
            self.db.run("UPDATE orders SET last_error=%s, updated_at=now() WHERE order_id=%s", (f"RESERVATION_{err.code}", order_id))
            return self.get(order_id)
        with self.db.tx() as cur:
            cur.execute("SELECT * FROM orders WHERE order_id=%s FOR UPDATE", (order_id,))
            row = cur.fetchone()
            if row["status"] != "PENDING":
                return to_order(row)
            event_id = str(uuid.uuid4())
            event = {"schemaVersion": 1, "eventId": event_id, "eventType": "order.created", "orderId": order_id,
                     "occurredAt": iso(now()), "attempt": 1, "reservationGeneration": gen,
                     "payload": {"itemId": row["item_id"], "quantity": row["quantity"]}}
            cur.execute("INSERT INTO outbox_events(event_id, order_id, event, origin_context) VALUES (%s,%s,%s,%s)",
                        (event_id, order_id, json.dumps(event), json.dumps(row["origin_context"])))
            cur.execute("UPDATE orders SET status='PROCESSING', attempt=1, current_event_id=%s, last_error=NULL, "
                        "version=version+1, updated_at=now() WHERE order_id=%s RETURNING *", (event_id, order_id))
            updated = cur.fetchone()
        log.info("order %s reserved and queued (event %s)", order_id, event_id, extra={"order_id": order_id, "event_id": event_id})
        return to_order(updated)

    def _fail_pending(self, order_id: str, code: str) -> dict:
        row = self.db.one("UPDATE orders SET status='FAILED', last_error=%s, version=version+1, updated_at=now() "
                          "WHERE order_id=%s AND status='PENDING' RETURNING *", (code, order_id))
        if row is None:
            return self.get(order_id)
        log.warning("order %s failed at reservation: %s", order_id, code, extra={"order_id": order_id})
        return to_order(row)

    def reconcile_pending(self):
        """Resume orders whose reservation outcome was ambiguous (timeouts/outages)."""
        rows = self.db.all("SELECT order_id, origin_context FROM orders WHERE status='PENDING' "
                           "AND updated_at < now() - interval '3 seconds' ORDER BY created_at LIMIT 20")
        for r in rows:
            with tracing.start_span("order.reconcile_pending", SpanKind.INTERNAL, parent=tracing.extract(r["origin_context"]),
                                    attributes={"agentmesh.order_id": str(r["order_id"])}):
                self.resume_pending(str(r["order_id"]))

    # ---------- outcomes
    def record_outcome(self, order_id: str, body, key: str) -> tuple[int, dict]:
        key = idempotency.require_key(key)
        oid = _uuid(order_id, "orderId")
        _uuid(body.outcomeId, "outcomeId"); _uuid(body.eventId, "eventId")
        if _uuid(body.paymentOrderId, "paymentOrderId") != oid:
            raise ApiError.unprocessable("paymentOrderId must equal the order id.", "PAYMENT_ORDER_MISMATCH")
        phash = idempotency.payload_hash({"orderId": oid, **body.model_dump()})
        op = f"outcome:{oid}"
        with self.db.tx() as cur:
            hit = self._outcome_replay(cur, op, key, phash, body.outcomeId)
            if hit:
                return hit
            cur.execute("SELECT * FROM orders WHERE order_id=%s", (oid,))
            order = cur.fetchone()
        if order is None:
            raise ApiError.not_found("Order not found.")
        self._check_outcome_applicable(order, body)
        if body.result == "FAILED":  # definitive failure releases exactly this generation before FAILED
            try:
                self.client.post(self.s.inventory_url, f"/internal/reservations/{oid}/release", op="inventory.release",
                                 peer="inventory-service", key=f"release:{oid}:{body.reservationGeneration}",
                                 json={"reservationGeneration": body.reservationGeneration})
            except ApiError as err:
                if err.status != 404:
                    raise
        new_status = {"SUCCEEDED": "COMPLETED", "FAILED": "FAILED", "UNKNOWN": "REVIEW_REQUIRED"}[body.result]
        note = None if body.result == "SUCCEEDED" else ("PAYMENT_FAILED" if body.result == "FAILED" else "PAYMENT_OUTCOME_UNKNOWN")
        with self.db.tx() as cur:
            idempotency.lock(cur, op, key)
            hit = self._outcome_replay(cur, op, key, phash, body.outcomeId)
            if hit:
                return hit
            cur.execute("SELECT * FROM orders WHERE order_id=%s FOR UPDATE", (oid,))
            order = cur.fetchone()
            self._check_outcome_applicable(order, body)
            cur.execute("UPDATE orders SET status=%s, attempt=%s, last_error=%s, version=version+1, updated_at=now() "
                        "WHERE order_id=%s RETURNING *", (new_status, body.attempt, note, oid))
            resp = to_order(cur.fetchone())
            cur.execute("INSERT INTO order_outcomes(outcome_id, order_id, event_id, reservation_generation, attempt, result, "
                        "request_hash, response) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                        (body.outcomeId, oid, body.eventId, body.reservationGeneration, body.attempt, body.result,
                         phash, json.dumps(resp)))
            idempotency.store(cur, op, key, phash, 200, resp)
        log.info("order %s outcome %s -> %s", oid, body.result, new_status, extra={"order_id": oid})
        return 200, resp

    def _outcome_replay(self, cur, op, key, phash, outcome_id):
        stored = idempotency.lookup(cur, op, key, phash)
        if stored:
            return stored
        cur.execute("SELECT request_hash, response FROM order_outcomes WHERE outcome_id=%s", (outcome_id,))
        row = cur.fetchone()
        if row:
            if row["request_hash"].strip() != phash:
                raise ApiError.conflict("outcomeId was already used with a different payload.", "OUTCOME_ID_REUSED")
            return 200, row["response"]
        return None

    @staticmethod
    def _check_outcome_applicable(order, body):
        if order["reservation_generation"] != body.reservationGeneration:
            raise ApiError.conflict("Outcome is for a stale reservation generation.", "STALE_GENERATION")
        if str(order["current_event_id"]) != body.eventId:
            raise ApiError.conflict("Outcome is for a superseded event.", "STALE_EVENT")
        if order["status"] != "PROCESSING":
            raise ApiError.conflict(f"Order is {order['status']}; outcome is not applicable.", "ILLEGAL_TRANSITION")

    # ---------- approved retry
    def retry(self, order_id: str, body, key: str) -> tuple[int, dict]:
        key = idempotency.require_key(key)
        oid = _uuid(order_id, "orderId")
        attempt_id = _uuid(body.recoveryAttemptId, "recoveryAttemptId")
        phash = idempotency.payload_hash({"orderId": oid, **body.model_dump()})
        op = f"retry:{oid}"
        with self.db.tx() as cur:
            hit = self._retry_replay(cur, op, key, phash, attempt_id)
            if hit:
                return hit
            cur.execute("SELECT * FROM orders WHERE order_id=%s", (oid,))
            order = cur.fetchone()
        if order is None:
            raise ApiError.not_found("Order not found.")
        self._check_retry_eligible(order, body.expectedVersion)
        gen = order["reservation_generation"]
        payment = self._reconcile_payment(oid)
        resolution, new_gen = "REPLAYED", gen + 1
        if payment is not None and payment["status"] == "SUCCEEDED":
            resolution, new_gen = "RECONCILED_COMPLETED", gen
            self._ensure_reserved(oid, order, gen)
            new_gen = self._current_reserved_generation(oid, gen)
        else:
            self._release_if_reserved(oid, gen)
            self._reserve(oid, order, gen + 1)
        with self.db.tx() as cur:
            idempotency.lock(cur, op, key)
            hit = self._retry_replay(cur, op, key, phash, attempt_id)
            if hit:
                return hit
            cur.execute("SELECT * FROM orders WHERE order_id=%s FOR UPDATE", (oid,))
            order = cur.fetchone()
            self._check_retry_eligible(order, body.expectedVersion)
            if resolution == "RECONCILED_COMPLETED":
                cur.execute("UPDATE orders SET status='COMPLETED', reservation_generation=%s, last_error=NULL, version=version+1, "
                            "updated_at=now() WHERE order_id=%s RETURNING *", (new_gen, oid))
            else:
                event_id = str(uuid.uuid4())
                event = {"schemaVersion": 1, "eventId": event_id, "eventType": "order.created", "orderId": oid,
                         "occurredAt": iso(now()), "attempt": 1, "reservationGeneration": new_gen,
                         "payload": {"itemId": order["item_id"], "quantity": order["quantity"]}}
                cur.execute("INSERT INTO outbox_events(event_id, order_id, event, origin_context) VALUES (%s,%s,%s,%s)",
                            (event_id, oid, json.dumps(event), json.dumps(tracing.inject())))
                cur.execute("UPDATE orders SET status='PROCESSING', reservation_generation=%s, attempt=1, current_event_id=%s, "
                            "last_error=NULL, version=version+1, updated_at=now() WHERE order_id=%s RETURNING *",
                            (new_gen, event_id, oid))
            resp = to_order(cur.fetchone())
            cur.execute("INSERT INTO recovery_attempts(attempt_id, order_id, from_generation, to_generation, resolution, response) "
                        "VALUES (%s,%s,%s,%s,%s,%s)", (attempt_id, oid, gen, new_gen, resolution, json.dumps(resp)))
            idempotency.store(cur, op, key, phash, 202, resp)
        log.info("order %s retry %s -> %s (generation %s)", oid, attempt_id, resolution, new_gen, extra={"order_id": oid})
        return 202, resp

    def _retry_replay(self, cur, op, key, phash, attempt_id):
        stored = idempotency.lookup(cur, op, key, phash)
        if stored:
            return stored
        cur.execute("SELECT response FROM recovery_attempts WHERE attempt_id=%s", (attempt_id,))
        row = cur.fetchone()
        return (202, row["response"]) if row else None

    @staticmethod
    def _check_retry_eligible(order, expected_version):
        if order["status"] not in TERMINAL_RETRYABLE:
            raise ApiError.conflict(f"Order is {order['status']}; only FAILED or REVIEW_REQUIRED orders can be retried.", "NOT_ELIGIBLE")
        if order["version"] != expected_version:
            raise ApiError.conflict("Order version changed.", "VERSION_CONFLICT")

    def _reconcile_payment(self, oid: str):
        try:
            return self.client.get(self.s.payment_url, f"/internal/payments/{oid}", op="payment.reconcile", peer="payment-service")
        except ApiError as err:
            if err.status == 404:
                return None
            raise

    def _reservation(self, oid: str, gen: int):
        try:
            return self.client.get(self.s.inventory_url, f"/internal/reservations/{oid}", params={"reservationGeneration": gen},
                                   op="inventory.query", peer="inventory-service")
        except ApiError as err:
            if err.status == 404:
                return None
            raise

    def _release_if_reserved(self, oid: str, gen: int):
        res = self._reservation(oid, gen)
        if res and res["status"] == "RESERVED":
            self.client.post(self.s.inventory_url, f"/internal/reservations/{oid}/release", op="inventory.release",
                             peer="inventory-service", key=f"release:{oid}:{gen}", json={"reservationGeneration": gen})

    def _reserve(self, oid: str, order, gen: int):
        self.client.post(self.s.inventory_url, "/internal/reservations", op="inventory.reserve", peer="inventory-service",
                         key=f"reserve:{oid}:{gen}", json={"orderId": oid, "reservationGeneration": gen,
                         "item": {"itemId": order["item_id"], "quantity": order["quantity"]}})

    def _ensure_reserved(self, oid: str, order, gen: int):
        res = self._reservation(oid, gen)
        if res is None or res["status"] == "RELEASED":
            self._reserve(oid, order, gen + 1)

    def _current_reserved_generation(self, oid: str, gen: int) -> int:
        res = self._reservation(oid, gen)
        return gen if res and res["status"] == "RESERVED" else gen + 1

    def reset(self):
        with self.db.tx() as cur:
            for t in ("recovery_attempts", "order_outcomes", "outbox_events", "orders", "idempotency"):
                cur.execute(f"DELETE FROM {t}")
