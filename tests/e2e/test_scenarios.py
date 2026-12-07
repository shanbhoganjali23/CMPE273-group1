"""Controlled failure scenarios beyond the primary payment-error flow."""
import json
import os
import time
import uuid

import pika
import pytest

from conftest import URLS, wait_for


def approve_and_wait(stack, incident, timeout=100):
    action = incident["recoveryActions"][0]
    assert action["status"] == "PENDING_APPROVAL"
    r = stack.call("control", "POST", f"/actions/{action['recoveryActionId']}/approval",
                   headers={**stack.op, "Idempotency-Key": f"a-{uuid.uuid4()}"},
                   json={"decision": "APPROVE", "expectedVersion": action["version"]})
    assert r.status_code == 200, r.text
    return wait_for(lambda: (a := stack.call("control", "GET", f"/actions/{action['recoveryActionId']}", stack.op).json())
                    and a["status"] in ("SUCCEEDED", "FAILED") and a, timeout, what="action finished")


def test_payment_latency_unknown_outcome_reconciled_without_double_charge(stack):
    stack.reset()
    stack.fault_payment("latency", 120, latency=5000)  # exceeds the worker's payment read timeout
    oid = stack.order(qty=2)["orderId"]
    o = stack.wait_order(oid, "REVIEW_REQUIRED", 30)  # outcome UNKNOWN: stock is NOT released on a timeout
    assert o["lastError"] == "PAYMENT_OUTCOME_UNKNOWN"
    assert stack.call("worker", "GET", f"/internal/failed-work/{oid}").json()["state"] == "REVIEW_REQUIRED"
    inc = stack.incident_for(oid, status="AWAITING_APPROVAL")
    assert inc["kind"] == "PAYMENT_LATENCY"
    assert inc["diagnosis"]["status"] == "AVAILABLE"
    assert "deadline" in inc["diagnosis"]["probableCause"].lower()
    assert inc["diagnosis"]["recommendedAction"]["actionId"] == "CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER"
    done = approve_and_wait(stack, inc)
    assert done["status"] == "SUCCEEDED", done
    # the late payment was found by reconciliation: the order completed without a second charge or a new event
    o = stack.get_order(oid)
    assert o["status"] == "COMPLETED"
    audit = stack.call("payment", "GET", f"/internal/payments/{oid}/audit").json()
    assert audit["successfulPayments"] == 1
    assert stack.call("inventory", "GET", "/internal/stock/demo-item").json()["consistent"]


def test_paused_consumer_backlog_detected_and_resumed(stack):
    stack.reset()
    stack.fault_worker("pause", 150)
    oid = stack.order(qty=1)["orderId"]
    time.sleep(3)
    assert stack.get_order(oid)["status"] == "PROCESSING"  # nothing consumed while paused
    q = stack.call("worker", "GET", "/internal/stats").json()["queues"]["orders.process"]
    assert q["ready"] >= 1 and q["consumers"] == 0
    inc = stack.incident_for(oid, status="AWAITING_APPROVAL", timeout=60)
    assert inc["kind"] == "QUEUE_BACKLOG"
    d = inc["diagnosis"]
    assert d["status"] == "AVAILABLE" and d["graphCompleteness"] == "PARTIAL"  # explicit gap: no consumer span
    assert "consumer" in d["probableCause"].lower()
    assert d["recommendedAction"]["actionId"] == "RESUME_WORKER_CONSUMER"
    done = approve_and_wait(stack, inc)
    assert done["status"] == "SUCCEEDED", done
    assert stack.get_order(oid)["status"] == "COMPLETED"
    assert stack.incident_for(oid, status="RESOLVED")["status"] == "RESOLVED"


def test_payment_retry_backlog_uses_retry_trace_and_can_resume_worker(stack):
    stack.reset()
    stack.fault_payment("error", 180)
    original = stack.order()
    oid = original["orderId"]
    stack.wait_order(oid, "FAILED")
    payment = stack.incident_for(oid, status="AWAITING_APPROVAL")
    assert payment["kind"] == "PAYMENT_ERRORS"
    stack.fault_worker("pause", 180)
    wait_for(lambda: not stack.call("worker", "GET", "/internal/stats").json()["consuming"], what="worker paused")

    first = payment["recoveryActions"][0]
    response = stack.call("control", "POST", f"/actions/{first['recoveryActionId']}/approval",
                          headers={**stack.op, "Idempotency-Key": f"a-{uuid.uuid4()}"},
                          json={"decision": "APPROVE", "expectedVersion": first["version"]})
    assert response.status_code == 200, response.text

    blocker_path = f"/incidents/{payment['incidentId']}/recovery-blocker"
    blocker = wait_for(lambda: (b := stack.call("control", "GET", blocker_path, stack.op).json()["blocker"])
                       and b["relatedIncidentId"] and b, timeout=40, what="linked Worker backlog")
    backlog_path = f"/incidents/{blocker['relatedIncidentId']}"
    backlog = wait_for(lambda: (i := stack.call("control", "GET", backlog_path, stack.op).json())
                       and i["status"] == "AWAITING_APPROVAL" and i, timeout=20, what="Worker recovery proposed")
    retry = stack.get_order(oid)
    assert retry["activeTraceId"] != retry["traceId"] == original["traceId"]
    assert any(r["type"] == "TRACE" and r["data"]["reference"].endswith(f"/{retry['activeTraceId']}/graph")
               for r in backlog["evidence"]["records"])
    assert backlog["diagnosis"]["recommendedAction"]["actionId"] == "RESUME_WORKER_CONSUMER"
    assert approve_and_wait(stack, backlog)["status"] == "SUCCEEDED"
    assert stack.get_order(oid)["status"] == "COMPLETED"


def test_duplicate_message_delivery_has_no_repeated_effect(stack):
    stack.reset()
    oid = stack.order(qty=2)["orderId"]
    stack.wait_order(oid, "COMPLETED")
    before = stack.get_order(oid)
    hist = stack.call("order", "GET", f"/orders/{oid}/history").json()
    ev = hist["events"][0]
    msg = {"schemaVersion": 1, "eventId": ev["eventId"], "eventType": "order.created", "orderId": oid,
           "occurredAt": ev["createdAt"], "attempt": 1, "reservationGeneration": 0,
           "context": {"traceparent": f"00-{before['traceId']}-{'1' * 16}-01"}, "payload": {"itemId": "demo-item", "quantity": 2}}
    n0 = stack.call("worker", "GET", "/internal/stats").json()["counters"]["duplicatesIgnored"]
    conn = pika.BlockingConnection(pika.URLParameters(os.environ.get("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/%2F")))
    ch = conn.channel()
    for _ in range(2):
        ch.basic_publish("agentmesh.orders", "order.created", json.dumps(msg).encode(), pika.BasicProperties(delivery_mode=2))
    conn.close()
    wait_for(lambda: stack.call("worker", "GET", "/internal/stats").json()["counters"]["duplicatesIgnored"] == n0 + 2, 20, what="duplicates ignored")
    after = stack.get_order(oid)
    assert after["version"] == before["version"] and after["status"] == "COMPLETED"
    assert stack.call("payment", "GET", f"/internal/payments/{oid}/audit").json()["successfulPayments"] == 1
    assert stack.call("inventory", "GET", "/internal/stock/demo-item").json()["reservedQuantity"] == 2


def test_invalid_message_is_quarantined_not_processed(stack):
    stack.reset()
    conn = pika.BlockingConnection(pika.URLParameters(os.environ.get("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/%2F")))
    conn.channel().basic_publish("agentmesh.orders", "order.created", b'{"not":"an order"}', pika.BasicProperties(delivery_mode=2))
    conn.close()
    wait_for(lambda: stack.call("worker", "GET", "/internal/stats").json()["counters"]["invalidMessages"] == 1, 15, what="quarantine")
    assert stack.call("worker", "GET", "/internal/stats").json()["queues"]["orders.dlq"]["ready"] == 1


@pytest.mark.parametrize("mode,reason", [("invalid", "INVALID_OUTPUT"), ("timeout", "DEADLINE_EXCEEDED"), ("unavailable", "PROVIDER_UNAVAILABLE")])
def test_ai_provider_failures_are_explicit_and_recoverable(stack, mode, reason):
    stack.reset()
    r = stack.call("control", "POST", "/simulations/ai-provider-fault", stack.op, json={"mode": mode, "count": 2})
    assert r.status_code == 200
    stack.fault_payment("error", 120)
    oid = stack.order()["orderId"]
    stack.wait_order(oid, "FAILED")
    inc = stack.incident_for(oid, status="ANALYZING", timeout=45)
    wait_for(lambda: stack.call("control", "GET", f"/incidents/{inc['incidentId']}", stack.op).json().get("diagnosis"), 30, what="diagnosis")
    inc = stack.call("control", "GET", f"/incidents/{inc['incidentId']}", stack.op).json()
    assert inc["diagnosis"]["status"] == "UNAVAILABLE" and inc["diagnosis"]["reasonCode"] == reason
    assert inc["recoveryActions"] == []  # no action is proposed from an unusable diagnosis
    # the provider recovers; a new analysis uses the same immutable evidence
    r = stack.call("control", "POST", f"/incidents/{inc['incidentId']}/analysis", stack.op)
    assert r.status_code == 200
    again = r.json()
    assert again["diagnosis"]["status"] == "AVAILABLE"
    assert again["status"] == "AWAITING_APPROVAL" and again["recoveryActions"][0]["status"] == "PENDING_APPROVAL"
    assert again["evidence"] == inc["evidence"]  # evidence is immutable
    stack.fault_payment("none", 1)


def test_lost_trace_context_yields_partial_graph(stack):
    stack.reset()
    assert stack.call("order", "PUT", "/internal/config/trace-propagation", json={"enabled": False}).status_code == 200
    try:
        o = stack.order()
        stack.wait_order(o["orderId"], "COMPLETED")
        g = wait_for(lambda: (x := stack.graph(o["traceId"])) and any(e["type"] == "MESSAGE_CORRELATION" for e in x["edges"]) and x, 20,
                     what="correlation edge")
        assert g["completeness"] == "PARTIAL"
        assert any("not preserved" in gap for gap in g["gaps"])
        assert len({n["traceId"] for n in g["nodes"]}) == 2  # consumer side lives in a separate trace
        assert stack.call("worker", "GET", "/internal/stats").json()["counters"]["contextGaps"] >= 1
    finally:
        stack.call("order", "PUT", "/internal/config/trace-propagation", json={"enabled": True})
