"""RabbitMQ topology, a confirmed publisher and passive queue statistics."""
import logging
import threading
import time

import pika

log = logging.getLogger("agentmesh.rabbit")
EXCHANGE = "agentmesh.orders"
ROUTING_CREATED, ROUTING_RETRY, ROUTING_DEAD = "order.created", "order.retry", "order.dead"
QUEUE_PROCESS, QUEUE_RETRY, QUEUE_DLQ = "orders.process", "orders.retry", "orders.dlq"
QUEUES = (QUEUE_PROCESS, QUEUE_RETRY, QUEUE_DLQ)


def connect(url: str, retries: int = 60, delay: float = 1.0) -> pika.BlockingConnection:
    params = pika.URLParameters(url)
    params.heartbeat = 60
    params.blocked_connection_timeout = 30
    params.socket_timeout = 5
    last = None
    for _ in range(retries):
        try:
            return pika.BlockingConnection(params)
        except Exception as ex:
            last = ex
            time.sleep(delay)
    raise RuntimeError(f"RabbitMQ unavailable: {last}")


def declare_topology(ch):
    """Durable exchange/queues. Retry queue dead-letters expired messages back to the work queue."""
    ch.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)
    ch.queue_declare(QUEUE_PROCESS, durable=True)
    ch.queue_declare(QUEUE_RETRY, durable=True, arguments={
        "x-dead-letter-exchange": EXCHANGE, "x-dead-letter-routing-key": ROUTING_CREATED})
    ch.queue_declare(QUEUE_DLQ, durable=True)
    ch.queue_bind(QUEUE_PROCESS, EXCHANGE, ROUTING_CREATED)
    ch.queue_bind(QUEUE_RETRY, EXCHANGE, ROUTING_RETRY)
    ch.queue_bind(QUEUE_DLQ, EXCHANGE, ROUTING_DEAD)


def queue_stats(url: str) -> dict:
    """Ready message count and consumer count per queue (passive declare, no side effects)."""
    conn = connect(url, retries=1)
    try:
        ch = conn.channel()
        out = {}
        for q in QUEUES:
            try:
                r = ch.queue_declare(q, passive=True)
                out[q] = {"ready": r.method.message_count, "consumers": r.method.consumer_count}
            except pika.exceptions.ChannelClosedByBroker:
                ch = conn.channel()
                out[q] = {"ready": 0, "consumers": 0, "missing": True}
        return out
    finally:
        conn.close()


def purge_all(url: str):
    conn = connect(url, retries=1)
    try:
        ch = conn.channel()
        declare_topology(ch)
        for q in QUEUES:
            ch.queue_purge(q)
    finally:
        conn.close()


class Publisher:
    """Thread-safe publisher with publisher confirms and automatic reconnect."""

    def __init__(self, url: str):
        self.url = url
        self.lock = threading.Lock()
        self.conn = None
        self.ch = None

    def _ensure(self):
        if self.conn is None or self.conn.is_closed or self.ch is None or self.ch.is_closed:
            self.conn = connect(self.url, retries=3)
            self.ch = self.conn.channel()
            self.ch.confirm_delivery()
            declare_topology(self.ch)

    def publish(self, routing_key: str, body: bytes, message_id: str, headers: dict | None = None,
                expiration_ms: int | None = None):
        with self.lock:
            try:
                self._ensure()
                props = pika.BasicProperties(content_type="application/json", delivery_mode=2, message_id=message_id,
                                             headers=headers or {},
                                             expiration=str(expiration_ms) if expiration_ms else None)
                self.ch.basic_publish(EXCHANGE, routing_key, body, props, mandatory=True)
            except Exception:
                self.close_quietly()
                raise

    def keepalive(self):
        with self.lock:
            try:
                if self.conn and self.conn.is_open:
                    self.conn.process_data_events(time_limit=0)
            except Exception:
                self.close_quietly()

    def healthy(self) -> bool:
        try:
            with self.lock:
                self._ensure()
            return True
        except Exception:
            return False

    def close_quietly(self):
        try:
            if self.conn and self.conn.is_open:
                self.conn.close()
        except Exception:
            pass
        self.conn = self.ch = None
