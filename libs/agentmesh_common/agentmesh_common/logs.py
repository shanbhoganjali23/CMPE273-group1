"""Structured JSON logging with trace correlation plus an in-memory ring buffer for evidence collection."""
import json
import logging
import sys
from collections import deque

from .timeutil import iso, now
from . import tracing

_buffer: deque = deque(maxlen=800)


class RingBufferHandler(logging.Handler):
    def emit(self, record: logging.LogRecord):
        try:
            _buffer.append({
                "timestamp": iso(now()), "level": record.levelname, "logger": record.name,
                "message": record.getMessage()[:500], "traceId": tracing.current_trace_id(),
                "orderId": getattr(record, "order_id", None), "eventId": getattr(record, "event_id", None)})
        except Exception:
            pass


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str):
        super().__init__()
        self.service = service

    def format(self, record):
        data = {"ts": iso(now()), "level": record.levelname, "service": self.service, "logger": record.name,
                "message": record.getMessage(), "traceId": tracing.current_trace_id()}
        for key in ("order_id", "event_id"):
            if getattr(record, key, None):
                data[key] = getattr(record, key)
        if record.exc_info:
            data["exception"] = self.formatException(record.exc_info)
        return json.dumps(data)


def setup_logging(service: str, level: str = "INFO"):
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(level)
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(JsonFormatter(service))
    root.addHandler(h)
    root.addHandler(RingBufferHandler())
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("pika").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


def recent_logs(order_id: str | None = None, limit: int = 50) -> list[dict]:
    items = [r for r in list(_buffer) if r["logger"].startswith("agentmesh") or r["logger"].startswith("svc")]
    if order_id:
        items = [r for r in items if r.get("orderId") == order_id or (order_id in r["message"])]
    return items[-limit:]
