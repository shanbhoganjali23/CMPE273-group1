#!/usr/bin/env python3
"""Deployment smoke test through the PUBLIC gateway only (the same /api surface the dashboard uses). Standard library only.

  python scripts/smoke_test.py https://<app-url>            # health, login, order, connected trace
  python scripts/smoke_test.py https://<app-url> --drill    # + failure -> incident -> diagnosis -> approval -> verified recovery
Credentials: SMOKE_USER / SMOKE_PASSWORD (default operator / operator123).
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

BASE = (sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else os.environ.get("BASE_URL", "http://localhost:8080")).rstrip("/")
DRILL = "--drill" in sys.argv
token = None
failures = []


def call(method, path, body=None, key=None, auth=True, timeout=30):
    headers = {"Content-Type": "application/json"}
    if auth and token:
        headers["Authorization"] = f"Bearer {token}"
    if key:
        headers["Idempotency-Key"] = key
    req = urllib.request.Request(BASE + path, method=method, headers=headers, data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw and r.headers.get("content-type", "").startswith("application/json") else raw.decode(errors="replace"))
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw.decode(errors="replace")


def wait(fn, timeout, what):
    end, last = time.time() + timeout, None
    while time.time() < end:
        try:
            last = fn()
            if last:
                return last
        except Exception as ex:
            last = ex
        time.sleep(1)
    raise AssertionError(f"timed out waiting for {what} (last: {last!r})")


def check(name, fn):
    t0 = time.time()
    try:
        fn()
        print(f"  PASS  {name} ({time.time() - t0:.1f}s)")
    except Exception as ex:
        failures.append(name)
        print(f"  FAIL  {name}: {ex}")


state = {}


def t_dashboard():
    s, body = call("GET", "/", auth=False)
    assert s == 200 and "AgentMesh" in body, f"dashboard HTML not served (status {s})"


def t_gateway_health():
    s, body = wait(lambda: (lambda r: r if r[0] == 200 else None)(call("GET", "/api/health/ready", auth=False)), 90, "control readiness")
    assert body.get("status") == "UP"


def t_auth():
    global token
    s, body = call("POST", "/api/auth/login", {"username": os.environ.get("SMOKE_USER", "operator"), "password": os.environ.get("SMOKE_PASSWORD", "operator123")}, auth=False)
    assert s == 200, f"login failed: {s} {body}"
    token = body["token"]
    s, _ = call("GET", "/api/incidents", auth=False)
    assert s == 401, "unauthenticated API access must be rejected"
    s, _ = call("GET", "/api/orders", auth=False)
    assert s == 401


def t_services_up():
    def ok():
        s, o = call("GET", "/api/platform/overview")
        return s == 200 and o["services"] and all(x["status"] == "UP" for x in o["services"]) and o
    o = wait(ok, 90, "all services UP")
    names = {x["name"] for x in o["services"]}
    assert {"order-service", "inventory-service", "payment-service", "worker-service", "analysis-service", "rabbitmq"} <= names


def t_order_and_trace():
    s, order = call("POST", "/api/orders", {"itemId": "demo-item", "quantity": 1}, key=f"smoke-{uuid.uuid4()}")
    assert s == 202, f"order rejected: {s} {order}"
    state["order"] = order
    done = wait(lambda: (lambda o: o if o["status"] == "COMPLETED" else None)(call("GET", f"/api/orders/{order['orderId']}")[1]), 40, "order COMPLETED")
    assert done["reservationGeneration"] == 0

    def graph():
        s, g = call("GET", f"/api/traces/{order['traceId']}/graph")
        return s == 200 and g["completeness"] == "COMPLETE" and g
    g = wait(graph, 40, "COMPLETE trace graph")
    kinds = {n["kind"] for n in g["nodes"]}
    assert {"PRODUCER", "CONSUMER"} <= kinds, "trace does not show the broker hop"
    producer = next(n for n in g["nodes"] if n["kind"] == "PRODUCER")
    consumer = next(n for n in g["nodes"] if n["kind"] == "CONSUMER")
    assert any(e["type"] == "PARENT_CHILD" and e["source"] == producer["id"] and e["target"] == consumer["id"] for e in g["edges"]), \
        "W3C trace context was not preserved across RabbitMQ"


def t_read_apis():
    for p in ("/api/incidents", "/api/simulations", "/api/platform/stock", "/api/traces", "/api/orders", "/api/platform/catalog"):
        s, _ = call("GET", p)
        assert s == 200, f"{p} -> {s}"


def t_drill():
    s, _ = call("POST", "/api/admin/reset")
    assert s == 200
    time.sleep(1)
    s, _ = call("POST", "/api/simulations/payment-fault", {"mode": "error", "ttlSeconds": 180})
    assert s == 200
    s, order = call("POST", "/api/orders", {"itemId": "demo-item", "quantity": 2}, key=f"drill-{uuid.uuid4()}")
    oid = order["orderId"]
    wait(lambda: call("GET", f"/api/orders/{oid}")[1]["status"] == "FAILED", 60, "order FAILED after bounded retries")

    def incident():
        for i in call("GET", "/api/incidents")[1]:
            if i["targetOrderId"] == oid and i["status"] == "AWAITING_APPROVAL" and i.get("diagnosis"):
                return i
    inc = wait(incident, 90, "incident with diagnosis awaiting approval")
    assert inc["diagnosis"]["status"] == "AVAILABLE" and inc["recoveryActions"][0]["status"] == "PENDING_APPROVAL"
    assert call("GET", f"/api/orders/{oid}")[1]["status"] == "FAILED", "recovery must not run before approval"
    a = inc["recoveryActions"][0]
    s, r = call("POST", f"/api/actions/{a['recoveryActionId']}/approval", {"decision": "APPROVE", "expectedVersion": a["version"]}, key=f"appr-{uuid.uuid4()}")
    assert s == 200 and r["status"] == "APPROVED", f"approval failed: {s} {r}"
    done = wait(lambda: (lambda x: x if x["status"] in ("SUCCEEDED", "FAILED") else None)(call("GET", f"/api/actions/{a['recoveryActionId']}")[1]), 120, "recovery finished")
    assert done["status"] == "SUCCEEDED" and all(done["verification"].values()), f"recovery not verified: {done}"
    assert call("GET", f"/api/incidents/{inc['incidentId']}")[1]["status"] == "RESOLVED"
    assert call("GET", f"/api/orders/{oid}")[1]["status"] == "COMPLETED"


print(f"Smoke test against {BASE}")
for name, fn in [("dashboard served", t_dashboard), ("gateway reaches control (health)", t_gateway_health), ("authentication enforced", t_auth),
                 ("all services and broker UP", t_services_up), ("order completes with connected trace", t_order_and_trace),
                 ("dashboard read APIs", t_read_apis)] + ([("failure drill: incident -> approval -> verified recovery", t_drill)] if DRILL else []):
    check(name, fn)
print("RESULT:", "FAILED " + ", ".join(failures) if failures else "all checks passed")
sys.exit(1 if failures else 0)
