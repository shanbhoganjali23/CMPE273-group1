"""Service outage and restart scenarios. Needs a way to stop/start services:
  E2E_STOP_CMD / E2E_START_CMD with a {svc} placeholder, e.g.
    local:   scripts/run-local.sh stop-one {svc}   /  scripts/run-local.sh start-one {svc}
    compose: docker compose stop {svc}-service      /  docker compose start {svc}-service
"""
import os
import subprocess
import time
import uuid

import pytest

from conftest import wait_for

STOP, START = os.environ.get("E2E_STOP_CMD"), os.environ.get("E2E_START_CMD")
pytestmark = pytest.mark.skipif(not (STOP and START), reason="set E2E_STOP_CMD and E2E_START_CMD to run outage tests")


def run(template, svc):
    subprocess.run(template.format(svc=svc), shell=True, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=120)


def test_service_unavailability_detected_and_auto_resolved(stack):
    stack.reset()
    run(STOP, "payment")
    try:
        oid = stack.order()["orderId"]
        stack.wait_order(oid, "FAILED", 40)  # unreachable payment: bounded retries then definitive failure
        inc = wait_for(lambda: next((i for i in stack.call("control", "GET", "/incidents", stack.op).json()
                                    if i["kind"] == "SERVICE_UNAVAILABLE" and "payment" in i["correlationKey"]), None), 60, what="outage incident")
        inc = wait_for(lambda: (x := stack.call("control", "GET", f"/incidents/{inc['incidentId']}", stack.op).json()).get("diagnosis") and x, 40,
                       what="diagnosis")
        assert any(r["source"] == "health:payment-service" for r in inc["evidence"]["records"])
        assert any(r["availability"] == "UNAVAILABLE" for r in inc["evidence"]["records"])  # payment lookups recorded as unavailable
        assert inc["diagnosis"]["status"] == "AVAILABLE" and "unavailable" in inc["diagnosis"]["probableCause"].lower()
        assert "recommendedAction" not in inc["diagnosis"]  # restarts are outside the action catalogue
    finally:
        run(START, "payment")
    resolved = wait_for(lambda: (x := stack.call("control", "GET", f"/incidents/{inc['incidentId']}", stack.op).json())["status"] == "RESOLVED" and x,
                        60, what="auto-resolution after readiness recovers")
    assert any("consecutive readiness" in t["event"] for t in resolved["timeline"])


def test_state_survives_service_restarts(stack):
    stack.reset()
    stack.fault_payment("error", 200)
    oid = stack.order()["orderId"]
    stack.wait_order(oid, "FAILED")
    inc = stack.incident_for(oid, status="AWAITING_APPROVAL")
    for svc in ("control", "order", "worker"):
        run(STOP, svc)
        run(START, svc)
    time.sleep(2)
    assert stack.get_order(oid)["status"] == "FAILED"  # persisted in PostgreSQL
    after = stack.call("control", "GET", f"/incidents/{inc['incidentId']}", stack.op).json()
    assert after["status"] == "AWAITING_APPROVAL" and after["evidence"] == inc["evidence"] and after["diagnosis"] == inc["diagnosis"]
    # recovery still works after restarts (approval -> execution -> verification)
    a = after["recoveryActions"][0]
    r = stack.call("control", "POST", f"/actions/{a['recoveryActionId']}/approval", headers={**stack.op, "Idempotency-Key": f"r-{uuid.uuid4()}"},
                   json={"decision": "APPROVE", "expectedVersion": a["version"]})
    assert r.status_code == 200
    done = wait_for(lambda: (x := stack.call("control", "GET", f"/actions/{a['recoveryActionId']}", stack.op).json())
                    and x["status"] in ("SUCCEEDED", "FAILED") and x, 90, what="recovery after restart")
    assert done["status"] == "SUCCEEDED"
