from contextlib import closing
from datetime import datetime, timezone
from importlib.util import module_from_spec, spec_from_file_location
import io
import json
from pathlib import Path
import smtplib
from urllib.error import HTTPError
from uuid import uuid4

import pytest


spec = spec_from_file_location(
    "incident_notifier", Path(__file__).resolve().parents[2] / "scripts" / "incident_notifier.py",
)
module = module_from_spec(spec)
spec.loader.exec_module(module)


class Demo:
    base_url = "http://localhost:8080"

    def __init__(self):
        self.order = {"orderId": str(uuid4()), "status": "PROCESSING"}
        created = datetime.fromtimestamp(102, timezone.utc).isoformat().replace("+00:00", "Z")
        self.incident = {
            "incidentId": str(uuid4()), "targetOrderId": self.order["orderId"],
            "kind": "PAYMENT_ERRORS", "status": "OPEN", "createdAt": created, "updatedAt": created,
            "timeline": [{"event": "Three charge attempts failed"}],
        }
        self.action_id = str(uuid4())
        self.path = f"/incidents/{self.incident['incidentId']}"
        self.action = {
            "recoveryActionId": self.action_id, "actionId": "CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER",
            "incidentId": self.incident["incidentId"], "targetOrderId": self.order["orderId"],
            "status": "SUCCEEDED", "verification": dict.fromkeys(module.VERIFY_FIELDS, True),
        }

    def get(self, path):
        return {
            "/incidents?limit=100": [self.incident],
            self.path: self.incident,
            f"/orders/{self.order['orderId']}": self.order,
            f"/actions/{self.action_id}": self.action,
        }[path]

    def recover(self):
        self.incident["status"] = "RESOLVED"
        self.incident["recoveryActions"] = [self.action]
        self.order["status"] = "COMPLETED"


@pytest.fixture
def demo(tmp_path):
    api = Demo()
    deliveries = []
    clock = [100]
    with closing(module.open_state(tmp_path)) as db:
        notifier = module.Notifier(db, api, "on-call@example.test", deliveries.append, lambda: clock[0])
        yield api, db, notifier, deliveries, clock


def test_payment_failure_and_verified_recovery_send_once_to_each_audience(demo):
    api, db, notifier, deliveries, clock = demo
    db.execute("INSERT INTO contacts VALUES (?, ?)", (api.order["orderId"], "customer@example.test"))
    db.execute("INSERT INTO contacts VALUES (?, ?)", (str(uuid4()), "unrelated@example.test"))
    clock[0] += 5
    notifier.poll()
    assert deliveries == []

    api.order["status"] = "FAILED"
    notifier.poll()
    assert [(d["event"], d["audience"], d["recipient"]) for d in deliveries] == [
        ("failure", "on-call", "on-call@example.test"), ("failure", "customer", "customer@example.test"),
    ]
    assert "Diagnosis pending" in deliveries[0]["body"]
    assert "Three charge attempts failed" in deliveries[0]["body"]
    assert "http" not in deliveries[1]["body"]
    assert api.incident["incidentId"] not in deliveries[1]["body"]
    notifier.poll()

    api.recover()
    api.action["verification"]["uniquePayment"] = False
    notifier.poll()
    assert len(deliveries) == 2

    api.action["verification"]["uniquePayment"] = True
    # A restarted notifier reuses the delivery keys and initial scope.
    restarted = module.Notifier(db, api, notifier.on_call, deliveries.append, lambda: clock[0])
    restarted.poll()
    restarted.poll()
    assert [(d["event"], d["audience"]) for d in deliveries] == [
        ("failure", "on-call"), ("failure", "customer"), ("resolved", "on-call"), ("resolved", "customer"),
    ]
    assert "Exactly one successful payment: verified" in deliveries[2]["body"]
    assert "your order is complete" in deliveries[3]["body"]


def test_transient_mail_error_retries_without_duplicate_admin_email(demo):
    api, db, notifier, deliveries, clock = demo
    db.execute("INSERT INTO contacts VALUES (?, ?)", (api.order["orderId"], "customer@example.test"))
    api.order["status"] = "FAILED"
    api.incident["diagnosis"] = {"status": "UNAVAILABLE", "reasonCode": "PROVIDER_UNAVAILABLE"}

    def send(delivery):
        if delivery["audience"] == "customer" and delivery["attempts"] == 1:
            raise smtplib.SMTPDataError(451, b"temporary rejection")
        deliveries.append(delivery)

    notifier.send = send
    clock[0] += 5
    notifier.poll()
    notifier.poll()
    assert len(deliveries) == 1
    assert "Diagnosis unavailable: PROVIDER_UNAVAILABLE" in deliveries[0]["body"]
    clock[0] += 2
    notifier.poll()
    assert [(d["audience"], d["attempts"]) for d in deliveries] == [("on-call", 1), ("customer", 2)]


def test_unmapped_customer_and_historical_incident(demo):
    api, _, notifier, deliveries, clock = demo
    api.order["status"] = "FAILED"
    clock[0] += 5
    created = api.incident["createdAt"]
    api.incident["createdAt"] = datetime.fromtimestamp(99, timezone.utc).isoformat()
    notifier.poll()
    assert deliveries == []
    api.incident["createdAt"] = created
    notifier.poll()
    api.recover()
    notifier.poll()
    assert [(d["event"], d["audience"]) for d in deliveries] == [("failure", "on-call"), ("resolved", "on-call")]


@pytest.mark.parametrize("mapped", [None, "mapped@example.test"])
def test_default_customer_and_order_specific_override(demo, mapped):
    api, db, _, deliveries, clock = demo
    default = "default@example.test"
    if mapped:
        db.execute("INSERT INTO contacts VALUES (?, ?)", (api.order["orderId"], mapped))
    notifier = module.Notifier(
        db, api, "on-call@example.test", deliveries.append, lambda: clock[0], default_customer=default,
    )
    api.order["status"] = "FAILED"
    clock[0] += 5
    notifier.poll()
    api.recover()
    notifier.poll()
    assert [(d["event"], d["recipient"]) for d in deliveries if d["audience"] == "customer"] == [
        ("failure", mapped or default), ("resolved", mapped or default),
    ]


def test_completed_order_skips_unsent_customer_failure_and_resolution(demo):
    api, db, notifier, deliveries, clock = demo
    db.execute("INSERT INTO contacts VALUES (?, ?)", (api.order["orderId"], "customer@example.test"))
    api.order["status"] = "FAILED"

    def send(delivery):
        if delivery["audience"] == "customer":
            raise smtplib.SMTPDataError(451, b"temporary rejection")
        deliveries.append(delivery)

    notifier.send = send
    clock[0] += 5
    notifier.poll()
    api.recover()
    clock[0] += 10
    notifier.poll()
    assert [(d["event"], d["audience"]) for d in deliveries] == [("failure", "on-call"), ("resolved", "on-call")]
    assert db.execute("SELECT state FROM deliveries WHERE audience='customer'").fetchone()[0] == "skipped"


def test_on_call_can_receive_resolution_after_initial_permanent_mail_failure(demo):
    api, db, notifier, deliveries, clock = demo
    api.order["status"] = "FAILED"

    def send(delivery):
        if delivery["event"] == "failure":
            raise smtplib.SMTPDataError(550, b"permanent rejection")
        deliveries.append(delivery)

    notifier.send = send
    clock[0] += 5
    notifier.poll()
    assert db.execute("SELECT state FROM deliveries WHERE event='failure'").fetchone()[0] == "failed"
    api.recover()
    notifier.poll()
    assert [(d["event"], d["audience"]) for d in deliveries] == [("resolved", "on-call")]


def test_smtp_render_has_stable_message_id(monkeypatch):
    messages = []

    class Mailbox:
        def __init__(self, host, port, timeout):
            assert (host, port) == ("127.0.0.1", 1025)

        def send_message(self, message):
            messages.append(message)

        def close(self):
            pass

    monkeypatch.setattr(module.smtplib, "SMTP", Mailbox)
    send = module.smtp_sender("127.0.0.1", 1025, "agentmesh@example.test")
    row = {"incident_id": str(uuid4()), "event": "failure", "audience": "customer",
           "recipient": "customer@example.test", "subject": "Order update", "body": "We're checking your order."}
    send(row)
    send(row)
    assert messages[0]["To"] == "customer@example.test"
    assert messages[0]["Message-ID"] == messages[1]["Message-ID"]


def test_api_uses_viewer_login_and_refreshes_on_expiration(monkeypatch):
    api = module.AgentMesh("http://localhost:8080", "viewer", "test-password")
    replies = iter([
        {"user": {"role": "viewer"}, "token": "first"},
        HTTPError("http://localhost:8080/api/incidents?limit=100", 401, "expired", {}, None),
        {"user": {"role": "viewer"}, "token": "second"},
        [],
    ])
    calls = []

    def open_request(request, timeout):
        calls.append((request.get_method(), request.selector, request.get_header("Authorization")))
        if request.get_method() == "POST":
            assert json.loads(request.data) == {"username": "viewer", "password": "test-password"}
        response = next(replies)
        if isinstance(response, HTTPError):
            raise response
        return io.BytesIO(json.dumps(response).encode())

    monkeypatch.setattr(api.opener, "open", open_request)
    assert api.get("/incidents?limit=100") == []
    assert calls == [
        ("POST", "/api/auth/login", None),
        ("GET", "/api/incidents?limit=100", "Bearer first"),
        ("POST", "/api/auth/login", None),
        ("GET", "/api/incidents?limit=100", "Bearer second"),
    ]
