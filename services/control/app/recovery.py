"""Approval-gated recovery: policy validation, approve/reject, exactly-once execution of catalogue steps, verification."""
import json
import logging
import time
import uuid

import httpx
import psycopg
from opentelemetry.trace import SpanKind

from agentmesh_common import idempotency, rabbit, tracing
from agentmesh_common.errors import ApiError
from .catalog import ALLOWED_BY_KIND, CATALOG
from .core import action_view, add_timeline, audit_rows, set_incident_status

log = logging.getLogger("agentmesh.control.recovery")
LIVE = ("PENDING_APPROVAL", "APPROVED", "EXECUTING", "VERIFYING")


class StepFailed(Exception):
    pass


class Recovery:
    def __init__(self, ctx, verify_timeout: float = 60.0):
        self.ctx, self.verify_timeout = ctx, verify_timeout

    # ------------------------------------------------------------------ proposal / policy
    def propose(self, incident_id: str, action_id: str, target: str, proposed_by: str, expected_version: int | None = None) -> dict:
        with self.ctx.db.tx() as cur:
            cur.execute("SELECT * FROM incidents WHERE incident_id=%s FOR UPDATE", (incident_id,))
            inc = cur.fetchone()
            if inc is None:
                raise ApiError.not_found("Incident not found.")
            if action_id not in CATALOG:
                raise ApiError.unprocessable(f"{action_id} is not in the action catalogue.", "UNKNOWN_ACTION")
            if action_id not in ALLOWED_BY_KIND.get(inc["kind"], []):
                raise ApiError.unprocessable(f"{action_id} is not allowed for {inc['kind']} incidents.", "ACTION_NOT_ALLOWED")
            if target != str(inc["target_order_id"]):
                raise ApiError.unprocessable("Action target must be the incident's target order.", "TARGET_MISMATCH")
            if inc["status"] == "RESOLVED":
                raise ApiError.conflict("Incident is already resolved.", "INCIDENT_RESOLVED")
            if expected_version is not None and inc["version"] != expected_version:
                raise ApiError.conflict("Incident version changed.", "VERSION_CONFLICT")
            aid = str(uuid.uuid4())
            try:
                with cur.connection.transaction():
                    cur.execute("INSERT INTO recovery_actions(recovery_action_id, incident_id, action_id, target_order_id, status, proposed_by) "
                                "VALUES (%s,%s,%s,%s,'PENDING_APPROVAL',%s) RETURNING *", (aid, incident_id, action_id, target, proposed_by))
                    row = cur.fetchone()
            except psycopg.errors.UniqueViolation:
                raise ApiError.conflict("This incident already has a live recovery action.", "ACTION_ALREADY_LIVE")
            cur.execute("INSERT INTO action_audit(recovery_action_id, kind, step, outcome, detail) VALUES (%s,'STATE','PROPOSED','OK',%s)",
                        (aid, f"proposed by {proposed_by}; approval required"))
            set_incident_status(cur, incident_id, "AWAITING_APPROVAL", f"Recovery action {action_id} proposed ({proposed_by}); awaiting human approval.")
            return action_view(row)

    # ------------------------------------------------------------------ approval
    def decide(self, action_id: str, decision: str, expected_version: int, principal: dict, key: str | None) -> dict:
        payload = {"actionId": action_id, "decision": decision, "expectedVersion": expected_version}
        result = {}

        def handler(cur):
            cur.execute("SELECT * FROM recovery_actions WHERE recovery_action_id=%s FOR UPDATE", (action_id,))
            row = cur.fetchone()
            if row is None:
                raise ApiError.not_found("Recovery action not found.")
            if row["version"] != expected_version:
                raise ApiError.conflict("Action version changed; reload and retry.", "VERSION_CONFLICT")
            if row["status"] != "PENDING_APPROVAL":
                raise ApiError.conflict(f"Action is {row['status']}; it can no longer be approved or rejected.", "NOT_PENDING")
            new = "APPROVED" if decision == "APPROVE" else "REJECTED"
            cur.execute("UPDATE recovery_actions SET status=%s, approver=%s, version=version+1, updated_at=now() "
                        "WHERE recovery_action_id=%s RETURNING *", (new, principal["name"], action_id))
            updated = cur.fetchone()
            cur.execute("INSERT INTO action_audit(recovery_action_id, kind, step, outcome, detail) VALUES (%s,'APPROVAL',%s,'OK',%s)",
                        (action_id, decision, f"{decision.lower()}d by {principal['name']}"))
            iid = str(row["incident_id"])
            if decision == "APPROVE":
                set_incident_status(cur, iid, "RECOVERING", f"{principal['name']} approved {row['action_id']}; executing.")
            else:
                add_timeline(cur, iid, f"{principal['name']} rejected {row['action_id']}. Incident remains unresolved.")
            result["approved"] = decision == "APPROVE"
            return 200, action_view(updated)

        status, body = idempotency.run(self.ctx.db, f"approval:{action_id}", key, payload, handler)
        idempotency.unwrap(status, body)
        if result.get("approved"):
            self.ctx.pool.submit(self.execute, action_id)
        return body

    # ------------------------------------------------------------------ execution
    def audit(self, action_id: str, kind: str, step: str, outcome: str, detail: str = ""):
        self.ctx.db.run("INSERT INTO action_audit(recovery_action_id, kind, step, outcome, detail) VALUES (%s,%s,%s,%s,%s)",
                        (action_id, kind, step, outcome, detail[:2000]))

    def _claim(self, action_id: str):
        """APPROVED -> EXECUTING exactly once (compare-and-set); resumed EXECUTING/VERIFYING actions are returned as-is."""
        with self.ctx.db.tx() as cur:
            cur.execute("UPDATE recovery_actions SET status='EXECUTING', version=version+1, updated_at=now() "
                        "WHERE recovery_action_id=%s AND status='APPROVED' RETURNING *", (action_id,))
            row = cur.fetchone()
            if row:
                return row, False
            cur.execute("SELECT * FROM recovery_actions WHERE recovery_action_id=%s AND status IN ('EXECUTING','VERIFYING')", (action_id,))
            return cur.fetchone(), True

    def resume_incomplete(self):
        for r in self.ctx.db.all("SELECT recovery_action_id FROM recovery_actions WHERE status IN ('APPROVED','EXECUTING','VERIFYING')"):
            self.ctx.pool.submit(self.execute, str(r["recovery_action_id"]))

    def _checkpoint(self, action_id: str) -> dict:
        return self.ctx.db.one("SELECT checkpoint FROM recovery_actions WHERE recovery_action_id=%s", (action_id,))["checkpoint"]

    def _save(self, action_id: str, **updates):
        cp = self._checkpoint(action_id)
        cp.update(updates)
        self.ctx.db.run("UPDATE recovery_actions SET checkpoint=%s, updated_at=now() WHERE recovery_action_id=%s", (json.dumps(cp), action_id))

    def _step(self, action_id: str, name: str, fn):
        cp = self._checkpoint(action_id)
        if name in cp.get("done", []):
            return
        last = None
        for attempt in range(1, 4):
            try:
                detail = fn() or ""
                self.audit(action_id, "STEP", name, "OK", detail)
                self._save(action_id, done=cp.get("done", []) + [name])
                return
            except ApiError as err:
                last = err
                if not err.retryable or attempt == 3:
                    break
                time.sleep(1.5 * attempt)
        self.audit(action_id, "STEP", name, "FAILED", f"{last.code}: {last.message}")
        raise StepFailed(f"{name} failed: {last.code}")

    def execute(self, action_id: str):
        ctx = self.ctx
        row, resumed = self._claim(action_id)
        if row is None:
            return  # another executor owns it, or it already finished: no duplicate effect
        iid, target, kind = str(row["incident_id"]), str(row["target_order_id"]), row["action_id"]
        s, c = ctx.s, ctx.client
        self.audit(action_id, "STATE", "EXECUTING", "OK", "resumed after restart" if resumed else "execution started")
        with tracing.start_span(f"recovery.execute {kind}", SpanKind.INTERNAL, attributes={"agentmesh.order_id": target}):
            try:
                if kind == "CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER":
                    self._payment_recovery(action_id, target)
                else:
                    self._resume_worker(action_id, target)
                self._verify_and_finish(action_id, iid, target)
            except StepFailed as ex:
                self._fail(action_id, iid, str(ex))
            except Exception as ex:
                log.exception("recovery %s crashed", action_id)
                self._fail(action_id, iid, f"unexpected error: {type(ex).__name__}")

    def _payment_recovery(self, aid: str, target: str):
        s, c = self.ctx.s, self.ctx.client
        self._step(aid, "CLEAR_PAYMENT_FAULT", lambda: c.put(s.payment_url, "/internal/faults", op="recovery.clear_payment_fault",
                   peer="payment-service", key=f"recovery:{aid}:clear-payment", json={"mode": "none", "ttlSeconds": 1}) and "payment fault cleared")

        def reconcile():
            try:
                p = c.get(s.payment_url, f"/internal/payments/{target}", op="recovery.reconcile_payment", peer="payment-service")
                return f"payment {p['paymentId']} is {p['status']}"
            except ApiError as err:
                if err.status == 404:
                    return "no payment recorded; safe to re-run the order"
                raise
        self._step(aid, "RECONCILE_PAYMENT", reconcile)
        retried = {}

        def retry():
            order = c.get(s.order_url, f"/orders/{target}", op="recovery.read_order", peer="order-service")
            retried["before"] = order
            if order["status"] not in ("FAILED", "REVIEW_REQUIRED"):
                return f"skipped: order is {order['status']}"
            exp = self._checkpoint(aid).get("expectedVersion", order["version"])
            self._save(aid, expectedVersion=exp)
            resp = c.post(s.order_url, f"/internal/orders/{target}/retries", op="recovery.retry_order", peer="order-service",
                          key=f"recovery:{aid}:retry", json={"recoveryAttemptId": aid, "expectedVersion": exp})
            retried["after"] = resp
            return f"order {resp['status']} (generation {order['reservationGeneration']} -> {resp['reservationGeneration']})"
        cp_done = self._checkpoint(aid).get("done", [])
        if "RETRY_ORDER" not in cp_done:
            self._step(aid, "RE_RESERVE_IF_RELEASED", lambda: "delegated to order-service retry (re-reserves a new generation when stock was released)")
            self._step(aid, "RETRY_ORDER", retry)

    def _resume_worker(self, aid: str, target: str):
        s, c = self.ctx.s, self.ctx.client
        self._step(aid, "CLEAR_WORKER_PAUSE", lambda: c.put(s.worker_url, "/internal/faults", op="recovery.resume_worker", peer="worker-service",
                   key=f"recovery:{aid}:resume-worker", json={"mode": "none", "ttlSeconds": 1}) and "worker pause cleared")

        def drain():
            deadline = time.time() + self.verify_timeout
            while time.time() < deadline:
                q = rabbit.queue_stats(s.rabbitmq_url)["orders.process"]
                if q["ready"] == 0 and q["consumers"] > 0:
                    return f"orders.process drained (consumers={q['consumers']})"
                time.sleep(1)
            raise ApiError.timeout("queue did not drain in time")
        self._step(aid, "WAIT_FOR_QUEUE_DRAIN", drain)

    def paused_worker_queue(self, target: str) -> dict | None:
        """Check that the paused consumer is blocking progress on a processing order."""
        ctx = self.ctx
        snapshot = ctx.snapshot
        queue = (snapshot.get("queues") or {}).get("orders.process") or {}
        fault = (snapshot.get("worker") or {}).get("fault") or {}
        if fault.get("mode") != "pause" or not queue.get("ready") or queue.get("consumers") != 0:
            return None
        try:
            order = ctx.poller.get(f"{ctx.s.order_url}/orders/{target}")
        except (httpx.HTTPError, ValueError):
            return None
        return queue if order.get("status") == "PROCESSING" else None

    def worker_blocker(self, incident_id: str) -> dict | None:
        """Explain a stalled payment recovery using current order and queue evidence."""
        ctx = self.ctx
        recovery = ctx.db.one("""
            SELECT i.target_order_id, last_action.status AS action_status
            FROM incidents i
            JOIN LATERAL (
                SELECT action_id, status FROM recovery_actions WHERE incident_id=i.incident_id
                ORDER BY created_at DESC, recovery_action_id DESC LIMIT 1
            ) last_action ON last_action.action_id='CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER'
            WHERE i.incident_id=%s AND i.status<>'RESOLVED'
        """, (incident_id,))
        if recovery is None or recovery["action_status"] not in ("VERIFYING", "FAILED"):
            return None
        target = str(recovery["target_order_id"])
        queue = self.paused_worker_queue(target)
        if queue is None:
            return None

        backlog = ctx.db.one("""
            SELECT incident_id FROM incidents
            WHERE kind='QUEUE_BACKLOG' AND target_order_id=%s AND status<>'RESOLVED'
            ORDER BY created_at DESC LIMIT 1
        """, (target,))
        return {"waitingMessages": queue["ready"], "consumerCount": queue["consumers"],
                "relatedIncidentId": str(backlog["incident_id"]) if backlog else None}

    # ------------------------------------------------------------------ verification
    def verify_once(self, target: str) -> dict:
        s, c = self.ctx.s, self.ctx.client
        order = c.get(s.order_url, f"/orders/{target}", op="verify.order", peer="order-service")
        completed = order["status"] == "COMPLETED"
        unique = False
        try:
            audit = c.get(s.payment_url, f"/internal/payments/{target}/audit", op="verify.payment", peer="payment-service")
            unique = audit["successfulPayments"] == 1
        except ApiError:
            pass
        stock_ok = False
        try:
            res = c.get(s.inventory_url, f"/internal/orders/{target}/reservations", op="verify.reservations", peer="inventory-service")
            item = order["item"]["itemId"]
            stock = c.get(s.inventory_url, f"/internal/stock/{item}", op="verify.stock", peer="inventory-service")
            live = [r for r in res if r["status"] == "RESERVED"]
            stock_ok = (stock["consistent"] and len(live) == 1 and live[0]["reservationGeneration"] == order["reservationGeneration"]
                        and live[0]["item"]["quantity"] == order["item"]["quantity"])
        except ApiError:
            pass
        return {"orderCompleted": completed, "uniquePayment": unique, "stockCorrect": stock_ok}

    def _verify_and_finish(self, aid: str, iid: str, target: str):
        with self.ctx.db.tx() as cur:
            cur.execute("UPDATE recovery_actions SET status='VERIFYING', version=version+1, updated_at=now() WHERE recovery_action_id=%s "
                        "AND status='EXECUTING'", (aid,))
            set_incident_status(cur, iid, "VERIFYING", "Recovery steps finished; verifying business result independently.")
        deadline, result = time.time() + self.verify_timeout, {"orderCompleted": False, "uniquePayment": False, "stockCorrect": False}
        while time.time() < deadline:
            try:
                result = self.verify_once(target)
            except ApiError:
                time.sleep(1)
                continue
            if all(result.values()):
                break
            time.sleep(1)
        self.audit(aid, "VERIFY", "VERIFY_BUSINESS_RESULT", "OK" if all(result.values()) else "FAILED", json.dumps(result))
        if all(result.values()):
            with self.ctx.db.tx() as cur:
                cur.execute("UPDATE recovery_actions SET status='SUCCEEDED', verification=%s, version=version+1, updated_at=now() "
                            "WHERE recovery_action_id=%s", (json.dumps(result), aid))
                set_incident_status(cur, iid, "RESOLVED", "Verified: order completed, exactly one payment, stock consistent. Incident resolved.")
            log.info("incident %s resolved by action %s", iid, aid, extra={"order_id": target})
        else:
            self._fail(aid, iid, f"verification did not pass: {json.dumps(result)}", result)

    def _fail(self, aid: str, iid: str, reason: str, verification: dict | None = None):
        with self.ctx.db.tx() as cur:
            cur.execute("UPDATE recovery_actions SET status='FAILED', verification=COALESCE(%s::jsonb, verification), version=version+1, "
                        "updated_at=now() WHERE recovery_action_id=%s", (json.dumps(verification) if verification else None, aid))
            cur.execute("INSERT INTO action_audit(recovery_action_id, kind, step, outcome, detail) VALUES (%s,'STATE','FAILED','FAILED',%s)", (aid, reason[:2000]))
            set_incident_status(cur, iid, "AWAITING_APPROVAL", f"Recovery failed: {reason[:300]}. The incident is NOT resolved; propose a new action.")
        log.error("recovery %s failed: %s", aid, reason)

    # ------------------------------------------------------------------ reads
    def get(self, action_id: str) -> dict:
        row = self.ctx.db.one("SELECT * FROM recovery_actions WHERE recovery_action_id=%s", (action_id,))
        if row is None:
            raise ApiError.not_found("Recovery action not found.")
        return action_view(row, audit_rows(self.ctx.db, action_id))
