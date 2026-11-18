"""Live API responses must validate against the JSON schemas in contracts/ (including documented extensions)."""
import json
import uuid
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from conftest import wait_for

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
REGISTRY = Registry().with_resources(
    (p.as_uri(), Resource.from_contents(json.loads(p.read_text()))) for p in CONTRACTS.glob("*.schema.json"))


def check(schema, definition, payload):
    uri = (CONTRACTS / schema).as_uri() + (f"#/$defs/{definition}" if definition else "")
    errors = list(Draft202012Validator({"$ref": uri}, registry=REGISTRY, format_checker=FormatChecker()).iter_errors(payload))
    assert not errors, f"{definition or schema}: {errors[0].message} at {list(errors[0].path)}"


def test_live_responses_match_contract_schemas(stack):
    stack.reset()
    stack.fault_payment("error", 120)
    o = stack.order(qty=2)
    check("common.schema.json", "Order", o)
    oid = o["orderId"]
    check("common.schema.json", "Order", stack.wait_order(oid, "FAILED"))
    check("common.schema.json", "Order", stack.get_order(oid))
    # error model
    for resp in (stack.call("order", "GET", f"/orders/{uuid.uuid4()}"),
                 stack.call("order", "GET", "/orders/not-a-uuid"),
                 stack.call("order", "GET", "/orders/x", headers={})):
        check("error.schema.json", None, resp.json())
    check("common.schema.json", "Health", stack.call("order", "GET", "/health/live", headers={}).json())
    # downstream services
    for svc, path in (("worker", f"/internal/failed-work/{oid}"), ):
        check("common.schema.json", "FailedWork", stack.call(svc, "GET", path).json())
    check("common.schema.json", "PaymentFault", stack.call("payment", "GET", "/internal/faults").json())
    check("common.schema.json", "WorkerFault", stack.call("worker", "GET", "/internal/faults").json())
    res = stack.call("inventory", "GET", f"/internal/reservations/{oid}", params={"reservationGeneration": 0})
    check("common.schema.json", "Reservation", res.json())
    inc = stack.incident_for(oid, status="AWAITING_APPROVAL")
    check("common.schema.json", "Incident", inc)
    check("common.schema.json", "IncidentList", stack.call("control", "GET", "/incidents", stack.op).json())
    check("diagnosis.schema.json", None, inc["diagnosis"])
    check("incident-evidence.schema.json", None, inc["evidence"])
    graph = stack.graph(o["traceId"])
    check("graph.schema.json", None, graph)
    action = stack.call("control", "GET", f"/actions/{inc['recoveryActions'][0]['recoveryActionId']}", stack.op).json()
    check("common.schema.json", "RecoveryAction", action)
    # complete AnalysisRequest as built by the control service is accepted by the analysis service and validates
    req = {"requestId": str(uuid.uuid4()), "incidentId": inc["incidentId"], "targetOrderId": oid, "traceIds": [o["traceId"]],
           "evidence": inc["evidence"], "graph": graph, "allowedActionIds": ["CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER"]}
    check("common.schema.json", "AnalysisRequest", req)
    r = stack.call("analysis", "POST", "/analysis", headers={**stack.svc, "Idempotency-Key": f"c-{uuid.uuid4()}"}, json=req)
    assert r.status_code == 200
    check("diagnosis.schema.json", None, r.json())
    # approve to exercise PaymentRequest/Payment/Reservation after recovery
    a = inc["recoveryActions"][0]
    stack.call("control", "POST", f"/actions/{a['recoveryActionId']}/approval", headers={**stack.op, "Idempotency-Key": f"k-{uuid.uuid4()}"},
               json={"decision": "APPROVE", "expectedVersion": a["version"]})
    done = wait_for(lambda: (x := stack.call("control", "GET", f"/actions/{a['recoveryActionId']}", stack.op).json())
                    and x["status"] in ("SUCCEEDED", "FAILED") and x, 90, what="recovery")
    check("common.schema.json", "RecoveryAction", done)
    assert done["status"] == "SUCCEEDED"
    check("common.schema.json", "Payment", stack.call("payment", "GET", f"/internal/payments/{oid}").json())
    check("common.schema.json", "Incident", stack.incident_for(oid, status="RESOLVED"))
