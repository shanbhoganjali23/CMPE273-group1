"""Normal order -> controlled failure -> incident -> connected trace -> AI diagnosis -> approval -> recovery -> verification."""
import time
import uuid

from conftest import wait_for


def test_normal_order_completes_with_connected_trace(stack):
    stack.reset()
    o = stack.order(qty=2)
    done = stack.wait_order(o["orderId"], "COMPLETED")
    assert done["reservationGeneration"] == 0
    g = wait_for(lambda: (x := stack.graph(o["traceId"])) and x["completeness"] == "COMPLETE" and x, 20, what="complete graph")
    services = {n["service"] for n in g["nodes"]}
    assert {"order-service", "inventory-service", "worker-service", "payment-service"} <= services
    kinds = {n["kind"] for n in g["nodes"]}
    assert {"PRODUCER", "CONSUMER"} <= kinds
    # the consumer span is a descendant of the producer span: W3C context crossed RabbitMQ
    by_id = {n["id"]: n for n in g["nodes"]}
    producer = next(n for n in g["nodes"] if n["kind"] == "PRODUCER")
    consumer = next(n for n in g["nodes"] if n["kind"] == "CONSUMER")
    assert any(e["type"] == "PARENT_CHILD" and e["source"] == producer["id"] and e["target"] == consumer["id"] for e in g["edges"])
    assert not any(e["type"] == "MESSAGE_CORRELATION" for e in g["edges"])
    assert {n["traceId"] for n in g["nodes"]} == {o["traceId"]}


def test_idempotent_order_creation(stack):
    stack.reset()
    key = f"idem-{uuid.uuid4()}"
    a, b = stack.order(key=key), stack.order(key=key)
    assert a == b  # original acceptance is replayed
    r = stack.call("order", "POST", "/orders", headers={**stack.svc, "Idempotency-Key": key}, json={"itemId": "demo-item", "quantity": 9})
    assert r.status_code == 409
    stack.wait_order(a["orderId"], "COMPLETED")
    stock = stack.call("inventory", "GET", "/internal/stock/demo-item").json()
    assert stock["reservedQuantity"] == 2 and stock["consistent"]


def test_out_of_stock_fails_without_event(stack):
    stack.reset()
    o = stack.order(item="scarce-item", qty=1)
    assert o["status"] == "FAILED"
    time.sleep(1.5)
    assert stack.call("worker", "GET", f"/internal/failed-work/{o['orderId']}").status_code == 404


def test_payment_failure_to_verified_recovery(stack):
    stack.reset()
    stack.fault_payment("error", 180)
    o = stack.order(qty=3)
    oid = o["orderId"]
    failed = stack.wait_order(oid, "FAILED")
    assert failed["attempt"] == 3  # bounded retries (3 attempts), then dead-lettered
    fw = stack.call("worker", "GET", f"/internal/failed-work/{oid}").json()
    assert fw["state"] == "DEAD_LETTERED"
    assert stack.call("worker", "GET", "/internal/stats").json()["queues"]["orders.dlq"]["ready"] == 1
    # stock was released by the definitive failure
    assert stack.call("inventory", "GET", "/internal/stock/demo-item").json()["reservedQuantity"] == 0

    inc = stack.incident_for(oid, status="AWAITING_APPROVAL")
    assert inc["kind"] == "PAYMENT_ERRORS"
    types = {r["type"] for r in inc["evidence"]["records"]}
    assert types == {"LOG", "METRIC", "TRACE", "PROCESSING"}
    assert inc["diagnosis"]["status"] == "AVAILABLE"
    assert inc["diagnosis"]["graphCompleteness"] == "COMPLETE"
    assert "payment" in inc["diagnosis"]["probableCause"].lower()
    ev_ids = {r["id"] for r in inc["evidence"]["records"] if r["availability"] == "AVAILABLE"}
    assert set(inc["diagnosis"]["evidenceIds"]) <= ev_ids  # diagnosis cites real evidence
    rec = inc["diagnosis"]["recommendedAction"]
    assert rec["actionId"] == "CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER" and rec["targetOrderId"] == oid
    action = inc["recoveryActions"][0]
    assert action["status"] == "PENDING_APPROVAL"

    # nothing executes before approval: the order is still failed and the fault is still active
    time.sleep(2)
    assert stack.get_order(oid)["status"] == "FAILED"
    assert stack.call("payment", "GET", "/internal/faults").json()["mode"] == "error"

    path = f"/actions/{action['recoveryActionId']}/approval"
    body = {"decision": "APPROVE", "expectedVersion": action["version"]}
    assert stack.call("control", "POST", path, json=body, headers={**stack.viewer, "Idempotency-Key": "v1"}).status_code == 403
    key = f"approve-{uuid.uuid4()}"
    r = stack.call("control", "POST", path, headers={**stack.op, "Idempotency-Key": key}, json=body)
    assert r.status_code == 200 and r.json()["status"] == "APPROVED" and r.json()["approverIdentity"] == "operator"
    # duplicate approval: same key replays; a different key cannot approve twice
    r2 = stack.call("control", "POST", path, headers={**stack.op, "Idempotency-Key": key}, json=body)
    assert r2.status_code == 200 and r2.json() == r.json()
    r3 = stack.call("control", "POST", path, headers={**stack.op, "Idempotency-Key": f"other-{uuid.uuid4()}"}, json=body)
    assert r3.status_code == 409

    done = wait_for(lambda: (a := stack.call("control", "GET", f"/actions/{action['recoveryActionId']}", stack.op).json())
                    and a["status"] in ("SUCCEEDED", "FAILED") and a, 90, what="action finished")
    assert done["status"] == "SUCCEEDED", done
    assert done["verification"] == {"orderCompleted": True, "uniquePayment": True, "stockCorrect": True}
    steps = [(a["step"], a["outcome"]) for a in done["audit"] if a["kind"] == "STEP"]
    assert [s for s, _ in steps] == ["CLEAR_PAYMENT_FAULT", "RECONCILE_PAYMENT", "RE_RESERVE_IF_RELEASED", "RETRY_ORDER"]
    final = stack.incident_for(oid, status="RESOLVED")
    assert final["status"] == "RESOLVED" and any("resolved" in t["event"].lower() for t in final["timeline"])
    o2 = stack.get_order(oid)
    assert o2["status"] == "COMPLETED" and o2["reservationGeneration"] == 1
    res = stack.call("inventory", "GET", f"/internal/orders/{oid}/reservations").json()
    assert [(r["reservationGeneration"], r["status"]) for r in res] == [(0, "RELEASED"), (1, "RESERVED")]
    assert stack.call("payment", "GET", f"/internal/payments/{oid}/audit").json()["successfulPayments"] == 1
    assert stack.call("inventory", "GET", "/internal/stock/demo-item").json()["consistent"]
    # no resolved-incident churn after recovery: the same failure must not reopen an incident
    time.sleep(8)
    open_inc = [i for i in stack.call("control", "GET", "/incidents", stack.op).json() if i["status"] != "RESOLVED"]
    assert open_inc == []


def test_rejection_leaves_incident_unresolved_and_executes_nothing(stack):
    stack.reset()
    stack.fault_payment("error", 120)
    oid = stack.order()["orderId"]
    stack.wait_order(oid, "FAILED")
    inc = stack.incident_for(oid, status="AWAITING_APPROVAL")
    action = inc["recoveryActions"][0]
    r = stack.call("control", "POST", f"/actions/{action['recoveryActionId']}/approval",
                   headers={**stack.op, "Idempotency-Key": f"rej-{uuid.uuid4()}"},
                   json={"decision": "REJECT", "expectedVersion": action["version"]})
    assert r.status_code == 200 and r.json()["status"] == "REJECTED"
    time.sleep(3)
    assert stack.get_order(oid)["status"] == "FAILED"
    assert stack.call("payment", "GET", "/internal/faults").json()["mode"] == "error"
    again = stack.call("control", "GET", f"/incidents/{inc['incidentId']}", stack.op).json()
    assert again["status"] != "RESOLVED"
    # a stale version cannot be used to approve a rejected action
    r = stack.call("control", "POST", f"/actions/{action['recoveryActionId']}/approval",
                   headers={**stack.op, "Idempotency-Key": f"late-{uuid.uuid4()}"},
                   json={"decision": "APPROVE", "expectedVersion": action["version"]})
    assert r.status_code == 409
    stack.fault_payment("none", 1)
