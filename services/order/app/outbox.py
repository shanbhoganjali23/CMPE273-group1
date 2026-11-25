"""Transactional-outbox publisher: restores the stored origin context, creates a PRODUCER span and injects its
context into the message so that the consumer can continue the same trace across RabbitMQ."""
import json
import logging
import threading

from opentelemetry.trace import SpanKind

from agentmesh_common import tracing
from agentmesh_common.rabbit import EXCHANGE, ROUTING_CREATED, Publisher

log = logging.getLogger("agentmesh.outbox")


class OutboxPublisher(threading.Thread):
    def __init__(self, db, service, rabbit_url: str):
        super().__init__(daemon=True, name="outbox-publisher")
        self.db, self.service = db, service
        self.publisher = Publisher(rabbit_url)
        self.stop_flag = threading.Event()
        self.ticks = 0

    def run(self):
        while not self.stop_flag.is_set():
            try:
                self.publish_batch()
                self.ticks += 1
                if self.ticks % 6 == 0:
                    self.service.reconcile_pending()
                self.publisher.keepalive()
            except Exception as ex:
                log.warning("outbox loop error: %s", ex)
            self.stop_flag.wait(0.4)

    def publish_batch(self):
        with self.db.tx() as cur:
            cur.execute("SELECT * FROM outbox_events WHERE published_at IS NULL ORDER BY created_at LIMIT 10 FOR UPDATE SKIP LOCKED")
            for row in cur.fetchall():
                event = dict(row["event"])
                parent = tracing.extract(row["origin_context"])
                with tracing.start_span("order.publish order.created", SpanKind.PRODUCER, parent=parent, attributes={
                        "agentmesh.event_id": str(row["event_id"]), "agentmesh.order_id": str(row["order_id"]),
                        "messaging.system": "rabbitmq", "messaging.destination": EXCHANGE,
                        "messaging.routing_key": ROUTING_CREATED}) as span:
                    if self.service.propagate_context:
                        event["context"] = tracing.inject()
                    else:  # evaluation mode only: simulates a producer that loses trace context
                        span.set_attribute("agentmesh.context_injected", False)
                    try:
                        self.publisher.publish(ROUTING_CREATED, json.dumps(event).encode(), str(row["event_id"]))
                    except Exception as ex:
                        cur.execute("UPDATE outbox_events SET publish_attempts=publish_attempts+1, last_error=%s WHERE event_id=%s",
                                    (str(ex)[:200], row["event_id"]))
                        tracing.mark_error("PUBLISH_FAILED", str(ex))
                        log.warning("publish failed for event %s: %s", row["event_id"], ex,
                                    extra={"order_id": str(row["order_id"]), "event_id": str(row["event_id"])})
                        break
                cur.execute("UPDATE outbox_events SET published_at=now(), publish_attempts=publish_attempts+1, last_error=NULL "
                            "WHERE event_id=%s", (row["event_id"],))
                log.info("published event %s for order %s", row["event_id"], row["order_id"],
                         extra={"order_id": str(row["order_id"]), "event_id": str(row["event_id"])})

    def stop(self):
        self.stop_flag.set()
        self.publisher.close_quietly()
