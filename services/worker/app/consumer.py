"""RabbitMQ consumer: extracts W3C trace context from the message, processes it exactly once in effect
(idempotent downstream calls + (eventId, attempt) de-duplication), retries with bounded delays and dead-letters."""
import json
import logging
import threading
import time

import pika
from opentelemetry.trace import SpanKind

from agentmesh_common import rabbit, tracing
from agentmesh_common.errors import ApiError
from agentmesh_common.timeutil import det_uuid
from . import faults
from .schemas import OrderEvent

log = logging.getLogger("agentmesh.worker")
RETRY_DELAYS_MS = {1: 1000, 2: 5000}
MAX_ATTEMPTS = 3


class OrderConsumer(threading.Thread):
    def __init__(self, db, client, settings, payment_timeout: float):
        super().__init__(daemon=True, name="order-consumer")
        self.db, self.client, self.s, self.payment_timeout = db, client, settings, payment_timeout
        self.stop_flag = threading.Event()
        self.connected = False
        self.consuming = False
        self.in_flight = 0
        self.counters = {"processed": 0, "retriesScheduled": 0, "deadLettered": 0, "duplicatesIgnored": 0,
                         "contextGaps": 0, "invalidMessages": 0}
        self.last_message_at = None

    # ---- connection loop
    def run(self):
        while not self.stop_flag.is_set():
            try:
                self.session()
            except Exception as ex:
                log.warning("consumer session ended: %s", ex)
            self.connected = self.consuming = False
            self.stop_flag.wait(2)

    def session(self):
        conn = rabbit.connect(self.s.rabbitmq_url)
        ch = conn.channel()
        rabbit.declare_topology(ch)
        ch.basic_qos(prefetch_count=1)
        self.pub = conn.channel()
        self.pub.confirm_delivery()
        self.connected = True
        tag = None
        try:
            while not self.stop_flag.is_set() and conn.is_open:
                paused = faults.paused()
                if paused and tag:
                    ch.basic_cancel(tag)
                    tag = None
                    self.consuming = False
                    log.warning("consumer paused by controlled fault")
                if not paused and not tag:
                    tag = ch.basic_consume(rabbit.QUEUE_PROCESS, on_message_callback=self.on_message)
                    self.consuming = True
                    log.info("consumer attached to %s", rabbit.QUEUE_PROCESS)
                conn.process_data_events(time_limit=0.5)
        finally:
            if conn.is_open:
                conn.close()

    # ---- message handling
    def on_message(self, ch, method, props, body):
        self.in_flight += 1
        try:
            decision = self.handle(body)
        except Exception as ex:
            log.exception("unexpected failure handling message: %s", ex)
            decision = "requeue"
        finally:
            self.in_flight -= 1
        if decision == "ack":
            ch.basic_ack(method.delivery_tag)
        else:
            time.sleep(2)  # avoid a hot redelivery loop while a dependency is down
            ch.basic_nack(method.delivery_tag, requeue=True)

    def handle(self, body: bytes) -> str:
        try:
            raw = json.loads(body)
            event = OrderEvent(**raw)
        except Exception as ex:
            self.counters["invalidMessages"] += 1
            log.error("invalid business envelope quarantined: %s", str(ex)[:200])
            self.dead_letter(body, {"reason": "INVALID_MESSAGE"})
            return "ack"
        parent = tracing.extract(raw.get("context"))
        gap = None if parent is not None else ("missing" if not raw.get("context") else "invalid")
        attrs = {"agentmesh.event_id": event.eventId, "agentmesh.order_id": event.orderId, "messaging.system": "rabbitmq",
                 "messaging.operation": "process", "messaging.source": rabbit.QUEUE_PROCESS,
                 "agentmesh.attempt": event.attempt, "agentmesh.context_preserved": parent is not None}
        if gap:
            attrs["agentmesh.context_gap"] = gap
        with tracing.start_span("worker.consume order.created", SpanKind.CONSUMER, parent=parent, attributes=attrs):
            if gap:
                self.counters["contextGaps"] += 1
                log.warning("trace context %s on event %s; starting a new trace (gap recorded)", gap, event.eventId,
                            extra={"order_id": event.orderId, "event_id": event.eventId})
            self.last_message_at = time.time()
            return self.process(event, parent is not None)

    def process(self, event: OrderEvent, preserved: bool) -> str:
        row = self.db.one("SELECT * FROM processing_attempts WHERE event_id=%s AND attempt=%s", (event.eventId, event.attempt))
        extra = {"order_id": event.orderId, "event_id": event.eventId}
        if row is not None and (row["outcome_reported"] or row["state"] == "RETRY_PENDING"):
            self.counters["duplicatesIgnored"] += 1
            tracing.set_attrs(agentmesh__duplicate=True)
            log.info("duplicate delivery of event %s attempt %s ignored (no repeated effect)", event.eventId, event.attempt, extra=extra)
            return "ack"
        if row is None:
            self.db.run("INSERT INTO processing_attempts(event_id, attempt, order_id, reservation_generation, state, context_preserved) "
                        "VALUES (%s,%s,%s,%s,'IN_PROGRESS',%s) ON CONFLICT DO NOTHING",
                        (event.eventId, event.attempt, event.orderId, event.reservationGeneration, preserved))
            result = None
        else:
            result = row["result"]  # decided earlier; only the outcome report is outstanding
        if result is None:
            result, error = self.charge(event)
            if result == "RETRY":
                return self.schedule_retry(event, error)
            self.db.run("UPDATE processing_attempts SET state='TERMINAL', result=%s, last_error=%s, updated_at=now() "
                        "WHERE event_id=%s AND attempt=%s", (result, error, event.eventId, event.attempt))
            if result in ("UNKNOWN", "FAILED"):
                state = "REVIEW_REQUIRED" if result == "UNKNOWN" else "DEAD_LETTERED"
                if state == "DEAD_LETTERED":
                    self.dead_letter(self.event_body(event, None), {"reason": error or "FAILED", "orderId": event.orderId})
                    self.counters["deadLettered"] += 1
                self.record_failed(event, state, error or result)
        return self.report(event, result)

    def charge(self, event: OrderEvent) -> tuple[str, str | None]:
        """Call Payment with a stable key per order (business uniqueness is orderId)."""
        try:
            pay = self.client.post(self.s.payment_url, "/internal/payments", op="payment.charge", peer="payment-service",
                                   key=f"payment:{event.orderId}", read_timeout=self.payment_timeout,
                                   json={"orderId": event.orderId, "item": event.payload.model_dump()})
            if pay.get("status") == "SUCCEEDED":
                return "SUCCEEDED", None
            return ("FAILED" if pay.get("status") == "FAILED" else "UNKNOWN"), f"PAYMENT_{pay.get('status')}"
        except ApiError as err:
            tracing.set_attrs(error__code=err.code)
            if err.status == 504:  # ambiguous: the charge may have happened
                log.warning("payment call timed out for order %s; outcome unknown", event.orderId,
                            extra={"order_id": event.orderId, "event_id": event.eventId})
                return "UNKNOWN", "PAYMENT_TIMEOUT"
            if err.status in (400, 404, 409, 422):
                return "FAILED", f"PAYMENT_REJECTED_{err.code}"
            if event.attempt >= MAX_ATTEMPTS:
                return "FAILED", f"RETRY_EXHAUSTED_{err.code}"
            return "RETRY", err.code

    def schedule_retry(self, event: OrderEvent, error: str) -> str:
        nxt = event.attempt + 1
        body = self.event_body(event, nxt)
        self.pub.basic_publish(rabbit.EXCHANGE, rabbit.ROUTING_RETRY, body, pika.BasicProperties(
            content_type="application/json", delivery_mode=2, message_id=event.eventId,
            expiration=str(RETRY_DELAYS_MS[event.attempt])), mandatory=True)
        self.db.run("UPDATE processing_attempts SET state='RETRY_PENDING', last_error=%s, updated_at=now() "
                    "WHERE event_id=%s AND attempt=%s", (error, event.eventId, event.attempt))
        self.record_failed(event, "RETRY_PENDING", error)
        self.counters["retriesScheduled"] += 1
        tracing.set_attrs(agentmesh__retry_scheduled=nxt)
        log.warning("payment failed (%s) for order %s attempt %s; retry %s in %sms", error, event.orderId, event.attempt, nxt,
                    RETRY_DELAYS_MS[event.attempt], extra={"order_id": event.orderId, "event_id": event.eventId})
        return "ack"

    def event_body(self, event: OrderEvent, attempt: int | None) -> bytes:
        msg = event.model_dump(exclude_none=True)
        if attempt:
            msg["attempt"] = attempt
        ctx = tracing.inject()  # continue the same trace through the retry/dead-letter queues
        if ctx:
            msg["context"] = ctx
        else:
            msg.pop("context", None)
        return json.dumps(msg).encode()

    def dead_letter(self, body: bytes, headers: dict):
        self.pub.basic_publish(rabbit.EXCHANGE, rabbit.ROUTING_DEAD, body, pika.BasicProperties(
            content_type="application/json", delivery_mode=2, headers={k: str(v) for k, v in headers.items()}), mandatory=True)

    def record_failed(self, event: OrderEvent, state: str, code: str):
        self.db.run("INSERT INTO failed_work(order_id, event_id, reservation_generation, attempt, state, last_error_code) "
                    "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (order_id) DO UPDATE SET event_id=EXCLUDED.event_id, "
                    "reservation_generation=EXCLUDED.reservation_generation, attempt=EXCLUDED.attempt, state=EXCLUDED.state, "
                    "last_error_code=EXCLUDED.last_error_code, updated_at=now()",
                    (event.orderId, event.eventId, event.reservationGeneration, event.attempt, state, code[:2048]))

    def report(self, event: OrderEvent, result: str) -> str:
        outcome_id = det_uuid(event.eventId, event.attempt, result)
        try:
            self.client.post(self.s.order_url, f"/internal/orders/{event.orderId}/outcomes", op="order.report_outcome",
                             peer="order-service", key=f"outcome:{outcome_id}",
                             json={"outcomeId": outcome_id, "eventId": event.eventId,
                                   "reservationGeneration": event.reservationGeneration, "attempt": event.attempt,
                                   "result": result, "paymentOrderId": event.orderId})
        except ApiError as err:
            if err.status not in (404, 409):
                log.warning("could not report outcome for %s (%s); will redeliver", event.orderId, err.code,
                            extra={"order_id": event.orderId, "event_id": event.eventId})
                return "requeue"
            log.warning("order service rejected outcome for %s (%s); treating as handled", event.orderId, err.code,
                        extra={"order_id": event.orderId, "event_id": event.eventId})
        self.db.run("UPDATE processing_attempts SET outcome_reported=TRUE, updated_at=now() WHERE event_id=%s AND attempt=%s",
                    (event.eventId, event.attempt))
        self.counters["processed"] += 1
        log.info("order %s processed: %s", event.orderId, result, extra={"order_id": event.orderId, "event_id": event.eventId})
        return "ack"

    def stop(self):
        self.stop_flag.set()
