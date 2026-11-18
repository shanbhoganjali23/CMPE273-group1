"""End-to-end tests run against a RUNNING stack (docker compose up, or scripts/run-local.sh start).

Environment: E2E_BASE (defaults to direct service ports), AGENTMESH_API_TOKEN, E2E_USER / E2E_PASSWORD.
"""
import os
import time
import uuid

import httpx
import pytest

TOKEN = os.environ.get("AGENTMESH_API_TOKEN", "dev-local-token")
URLS = {
    "order": os.environ.get("ORDER_BASE_URL", "http://localhost:8081"),
    "inventory": os.environ.get("INVENTORY_BASE_URL", "http://localhost:8082"),
    "payment": os.environ.get("PAYMENT_BASE_URL", "http://localhost:8083"),
    "worker": os.environ.get("WORKER_BASE_URL", "http://localhost:8084"),
    "analysis": os.environ.get("ANALYSIS_BASE_URL", "http://localhost:8001"),
    "control": os.environ.get("CONTROL_BASE_URL", "http://localhost:8002"),
}


def wait_for(fn, timeout=40.0, interval=0.5, what="condition"):
    deadline, last = time.time() + timeout, None
    while time.time() < deadline:
        try:
            last = fn()
            if last:
                return last
        except Exception as ex:  # keep polling while services settle
            last = ex
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {what}; last={last!r}")


class Stack:
    def __init__(self):
        self.http = httpx.Client(timeout=30)
        self.svc = {"Authorization": f"Bearer {TOKEN}"}
        r = self.http.post(URLS["control"] + "/auth/login", json={"username": os.environ.get("E2E_USER", "operator"),
                                                                  "password": os.environ.get("E2E_PASSWORD", "operator123")})
        r.raise_for_status()
        self.op = {"Authorization": f"Bearer {r.json()['token']}"}
        v = self.http.post(URLS["control"] + "/auth/login", json={"username": "viewer", "password": "viewer123"})
        self.viewer = {"Authorization": f"Bearer {v.json()['token']}"} if v.status_code == 200 else None

    def call(self, svc, method, path, headers=None, **kw):
        return self.http.request(method, URLS[svc] + path, headers=headers or self.svc, **kw)

    def reset(self):
        r = self.call("control", "POST", "/admin/reset", self.op)
        assert r.status_code == 200 and all(v == "RESET" for v in r.json().values()), r.text
        time.sleep(1)

    def fault_payment(self, mode, ttl=120, latency=None):
        body = {"mode": mode, "ttlSeconds": ttl, **({"latencyMs": latency} if latency is not None else {})}
        r = self.call("control", "POST", "/simulations/payment-fault", self.op, json=body)
        assert r.status_code == 200, r.text

    def fault_worker(self, mode, ttl=120):
        r = self.call("control", "POST", "/simulations/worker-pause", self.op, json={"mode": mode, "ttlSeconds": ttl})
        assert r.status_code == 200, r.text

    def order(self, item="demo-item", qty=2, key=None):
        r = self.call("order", "POST", "/orders", headers={**self.svc, "Idempotency-Key": key or f"e2e-{uuid.uuid4()}"},
                      json={"itemId": item, "quantity": qty})
        assert r.status_code == 202, r.text
        return r.json()

    def get_order(self, oid):
        return self.call("order", "GET", f"/orders/{oid}").json()

    def wait_order(self, oid, status, timeout=40):
        return wait_for(lambda: (o := self.get_order(oid))["status"] == status and o, timeout, what=f"order {status}")

    def incident_for(self, oid, timeout=45, status=None):
        def find():
            for i in self.call("control", "GET", "/incidents?limit=50", self.op).json():
                if i["targetOrderId"] == oid and (status is None or i["status"] == status):
                    return i
        return wait_for(find, timeout, what=f"incident for {oid} {status or ''}")

    def graph(self, trace_id):
        return self.call("analysis", "GET", f"/traces/{trace_id}/graph").json()


@pytest.fixture(scope="session")
def stack():
    s = Stack()
    yield s
    try:
        s.fault_payment("none", 1)
        s.fault_worker("none", 1)
    except Exception:
        pass
