"""Periodic detection of unavailable services, payment errors, high latency and queue backlog."""
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

from agentmesh_common import rabbit
from agentmesh_common.config import env_float, env_int
from agentmesh_common.timeutil import iso, now
from .catalog import KIND_TITLES
from .core import add_timeline, set_incident_status

log = logging.getLogger("agentmesh.control.detector")


class Detector(threading.Thread):
    def __init__(self, ctx, pipeline):
        super().__init__(daemon=True, name="detector")
        self.ctx, self.pipeline = ctx, pipeline
        self.stop_flag = threading.Event()
        self.interval = env_float("DETECT_INTERVAL_SECONDS", 3.0)
        self.err_threshold = env_int("PAYMENT_ERROR_THRESHOLD", 3)
        self.window = env_int("PAYMENT_ERROR_WINDOW_SECONDS", 30)
        self.latency_ms = env_int("LATENCY_P95_THRESHOLD_MS", 1500)
        self.backlog_seconds = env_float("BACKLOG_SECONDS", 8.0)
        self.down_after, self.up_after = env_int("UNAVAILABLE_CONSECUTIVE", 2), env_int("HEALTHY_CONSECUTIVE", 3)
        self.fail_count: dict[str, int] = {}
        self.ok_count: dict[str, int] = {}
        self.backlog_since: float | None = None
        self.pool = ThreadPoolExecutor(max_workers=8)

    def run(self):
        while not self.stop_flag.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("detector tick failed")
            self.stop_flag.wait(self.interval)

    # ---------------------------------------------------------------- data collection
    def _health(self, name: str, url: str) -> dict:
        started = time.perf_counter()
        try:
            self.ctx.poller.get(url + "/health/ready")
            return {"name": name, "status": "UP", "latencyMs": int((time.perf_counter() - started) * 1000), "checkedAt": iso(now())}
        except Exception as ex:
            return {"name": name, "status": "DOWN", "latencyMs": None, "checkedAt": iso(now()), "detail": type(ex).__name__}

    def _safe(self, url: str):
        try:
            return self.ctx.poller.get(url)
        except Exception:
            return None

    def _since(self, key: str):
        row = self.ctx.db.one("SELECT max(resolved_at) AS t FROM incidents WHERE correlation_key=%s", (key,))
        return iso(row["t"]) if row and row["t"] else None

    def tick(self):
        s = self.ctx.s
        targets = {"order-service": s.order_url, "inventory-service": s.inventory_url, "payment-service": s.payment_url,
                   "worker-service": s.worker_url, "analysis-service": s.analysis_url}
        services = list(self.pool.map(lambda kv: self._health(*kv), targets.items()))
        since = self._since("payment:errors")
        pay_url = f"{s.payment_url}/internal/stats?windowSeconds={self.window}" + (f"&since={quote(since)}" if since else "")
        pay = self._safe(pay_url) if self._is_up(services, "payment-service") else None
        lat_since = self._since("payment:latency")
        pay_lat = self._safe(f"{s.payment_url}/internal/stats?windowSeconds={self.window}" + (f"&since={quote(lat_since)}" if lat_since else "")) \
            if self._is_up(services, "payment-service") else None
        worker = self._safe(s.worker_url + "/internal/stats") if self._is_up(services, "worker-service") else None
        order = self._safe(s.order_url + "/internal/stats") if self._is_up(services, "order-service") else None
        try:
            queues = rabbit.queue_stats(s.rabbitmq_url)
            services.append({"name": "rabbitmq", "status": "UP", "latencyMs": None, "checkedAt": iso(now())})
        except Exception as ex:
            queues = None
            services.append({"name": "rabbitmq", "status": "DOWN", "latencyMs": None, "checkedAt": iso(now()), "detail": type(ex).__name__})
        services.insert(0, {"name": "control-service", "status": "UP", "latencyMs": 0, "checkedAt": iso(now())})
        counts = self.ctx.db.one("SELECT count(*) FILTER (WHERE status<>'RESOLVED')::int AS open, count(*)::int AS total FROM incidents")
        self.ctx.snapshot = {"generatedAt": iso(now()), "services": services, "queues": queues, "payment": pay or pay_lat, "worker": worker,
                             "orders": order, "incidents": {"open": counts["open"], "total": counts["total"]},
                             "thresholds": {"paymentErrors": self.err_threshold, "windowSeconds": self.window,
                                            "latencyP95Ms": self.latency_ms, "backlogSeconds": self.backlog_seconds}}
        self.evaluate(services, pay, pay_lat, worker, queues)

    @staticmethod
    def _is_up(services, name):
        return any(s["name"] == name and s["status"] == "UP" for s in services)

    # ---------------------------------------------------------------- rules
    def evaluate(self, services, pay, pay_lat, worker, queues):
        alerts = []
        if pay and pay["errors"] >= self.err_threshold and pay["recentErrorOrderIds"]:
            alerts.append(("PAYMENT_ERRORS", "payment:errors", pay["recentErrorOrderIds"][0],
                           f"{pay['errors']} payment errors in the last {pay['windowSeconds']}s (threshold {self.err_threshold})."))
        if pay_lat and pay_lat["p95LatencyMs"] >= self.latency_ms and pay_lat["recentSlowOrderIds"]:
            alerts.append(("PAYMENT_LATENCY", "payment:latency", pay_lat["recentSlowOrderIds"][0],
                           f"Payment p95 latency {pay_lat['p95LatencyMs']} ms exceeds {self.latency_ms} ms."))
        if queues:
            ready = queues["orders.process"]["ready"]
            self.backlog_since = (self.backlog_since or time.time()) if ready > 0 else None
            if self.backlog_since and time.time() - self.backlog_since >= self.backlog_seconds:
                oldest = self._oldest_processing()
                if oldest:
                    c = queues["orders.process"]["consumers"]
                    alerts.append(("QUEUE_BACKLOG", "queue:orders.process", oldest,
                                   f"{ready} message(s) waiting on orders.process for {int(time.time() - self.backlog_since)}s with {c} consumer(s)."))
        for svc in services:
            name = svc["name"]
            if svc["status"] == "DOWN":
                self.fail_count[name] = self.fail_count.get(name, 0) + 1
                self.ok_count[name] = 0
                if self.fail_count[name] >= self.down_after:
                    latest = self._latest_order()
                    if latest:
                        alerts.append(("SERVICE_UNAVAILABLE", f"service:{name}", latest, f"{name} failed {self.fail_count[name]} consecutive readiness checks."))
            else:
                self.fail_count[name] = 0
                self.ok_count[name] = self.ok_count.get(name, 0) + 1
                if self.ok_count[name] == self.up_after:
                    self._resolve_service_incident(name)
        for kind, key, target, headline in alerts:
            iid, created = self.pipeline.open_or_bump(kind, key, target, headline)
            if created:
                self.ctx.pool.submit(self.pipeline.run, iid)

    def _orders(self, status=None):
        url = self.ctx.s.order_url + "/orders?limit=50" + (f"&status={status}" if status else "")
        return self._safe(url) or []

    def _oldest_processing(self):
        orders = self._orders("PROCESSING")
        return orders[-1]["orderId"] if orders else None

    def _latest_order(self):
        orders = self._orders()
        return orders[0]["orderId"] if orders else None

    def _resolve_service_incident(self, name: str):
        """A service outage has no catalogue action; it resolves once readiness has been healthy for N consecutive checks."""
        row = self.ctx.db.one("SELECT incident_id FROM incidents WHERE correlation_key=%s AND status<>'RESOLVED'", (f"service:{name}",))
        if row:
            with self.ctx.db.tx() as cur:
                set_incident_status(cur, str(row["incident_id"]), "RESOLVED",
                                    f"{name} passed {self.up_after} consecutive readiness checks; incident resolved.")

    def stop(self):
        self.stop_flag.set()
