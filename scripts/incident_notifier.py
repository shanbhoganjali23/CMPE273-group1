#!/usr/bin/env python3
"""Read-only payment incident notifications for the AgentMesh demo."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
from email.errors import MessageError
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate
import getpass
import hashlib
import json
import logging
import os
from pathlib import Path
import smtplib
import sqlite3
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

LOG = logging.getLogger("incident-notifier")
MAX_ATTEMPTS = 5
CLAIM_SECONDS = 120
VERIFY_FIELDS = {
    "orderCompleted": "Order completed",
    "uniquePayment": "Exactly one successful payment",
    "stockCorrect": "Inventory consistent",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS scope (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    base_url TEXT NOT NULL,
    started_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contacts (
    order_id TEXT PRIMARY KEY,
    recipient TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tracked_incidents (
    incident_id TEXT PRIMARY KEY,
    done INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS deliveries (
    incident_id TEXT NOT NULL,
    event TEXT NOT NULL,
    audience TEXT NOT NULL,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    due_at REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (incident_id, event, audience)
);
"""


def email_address(value):
    try:
        return Address(addr_spec=value).addr_spec
    except (ValueError, MessageError) as error:
        raise argparse.ArgumentTypeError("Expected one email address.") from error


def open_state(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(directory / "notifier.sqlite3", isolation_level=None)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class AgentMesh:
    def __init__(self, base_url, username, password):
        self.base_url = base_url.rstrip("/")
        self.username, self.password = username, password
        self.token = None
        self.opener = build_opener(NoRedirects())

    def _request(self, path, body=None):
        headers = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        elif self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = Request(self.base_url + "/api" + path, data=body, headers=headers)
        with self.opener.open(request, timeout=5) as response:
            return json.load(response)

    def _login(self):
        result = self._request("/auth/login", json.dumps({
            "username": self.username, "password": self.password,
        }).encode())
        if result.get("user", {}).get("role") != "viewer":
            raise RuntimeError("The notifier requires an AgentMesh viewer account.")
        self.token = result["token"]

    def get(self, path):
        if not self.token:
            self._login()
        try:
            return self._request(path)
        except HTTPError as error:
            if error.code != 401:
                raise
        self.token = None
        self._login()
        return self._request(path)


def diagnosis_lines(incident):
    diagnosis = incident.get("diagnosis") or {}
    if diagnosis.get("status") == "UNAVAILABLE":
        return [f"Diagnosis unavailable: {diagnosis.get('reasonCode', 'unknown')}. See the incident for updates."]
    if diagnosis.get("status") != "AVAILABLE":
        return ["Diagnosis pending. See the incident for updates."]
    lines = [f"Probable cause: {diagnosis['probableCause']}"]
    if diagnosis.get("uncertainty"):
        lines.append(f"Uncertainty: {diagnosis['uncertainty']}")
    evidence_ids = set(diagnosis.get("evidenceIds", []))
    evidence = (incident.get("evidence") or {}).get("records", [])
    cited = [record for record in evidence if record.get("id") in evidence_ids]
    lines.extend(f"Evidence ({record['source']}): {record['data']['summary']}" for record in cited[:3])
    action = diagnosis.get("recommendedAction")
    if action:
        lines.append(f"Suggested action: {action['actionId']}. {action.get('reason', '')}")
    return lines


def render(incident, base_url, event, audience, action=None):
    order = incident["targetOrderId"]
    if audience == "customer":
        if event == "failure":
            return f"Update on order {order}", (
                f"A payment processing issue prevented order {order} from completing. "
                "We're working on it. You don't need to place another order right now. "
                "We'll email you once we've confirmed the recovery."
            )
        return f"Order {order} is confirmed", f"We've confirmed payment for order {order}, and your order is complete."

    incident_id = incident["incidentId"]
    lines = [
        f"Incident: {incident_id}",
        f"Order: {order}",
        f"Detected at: {incident['createdAt']}",
        f"Dashboard: {base_url}/incidents/{incident_id}",
    ]
    if event == "failure":
        subject = f"Payment processing failed for order {order}"
        timeline = incident.get("timeline", [])
        signal = timeline[0]["event"] if timeline else "Payment Errors incident detected."
        lines.extend(["Observed order state: FAILED", f"Signal: {signal}"])
    else:
        subject = f"Recovery verified for order {order}"
        lines.extend([
            f"Resolved at: {incident.get('resolvedAt', incident['updatedAt'])}",
            f"Action: {action['actionId']} ({action['status']})",
            *(f"{label}: verified" for label in VERIFY_FIELDS.values()),
        ])
    return subject, "\n".join(lines + [""] + diagnosis_lines(incident))


class Notifier:
    def __init__(self, db, api, on_call, send, clock=time.time, *, default_customer=None):
        self.db, self.api, self.on_call, self.send, self.clock = db, api, on_call, send, clock
        self.default_customer = default_customer
        now = datetime.fromtimestamp(clock(), timezone.utc).isoformat(timespec="milliseconds")
        db.execute("INSERT OR IGNORE INTO scope VALUES (1, ?, ?)", (api.base_url, now))
        scope = db.execute("SELECT * FROM scope WHERE singleton=1").fetchone()
        if scope["base_url"] != api.base_url:
            raise RuntimeError("This state directory belongs to another dashboard. Use a separate --state-dir.")
        self.started_at = datetime.fromisoformat(scope["started_at"])

    def poll(self):
        try:
            for incident in self.api.get("/incidents?limit=100"):
                if (incident["kind"] == "PAYMENT_ERRORS"
                        and datetime.fromisoformat(incident["createdAt"].replace("Z", "+00:00")) >= self.started_at):
                    incident_id = str(UUID(incident["incidentId"]))
                    self.db.execute("INSERT OR IGNORE INTO tracked_incidents(incident_id) VALUES (?)", (incident_id,))
        except (URLError, TimeoutError, ValueError) as error:
            LOG.warning("Incident scan unavailable (%s). Will retry.", type(error).__name__)

        tracked = self.db.execute("SELECT incident_id FROM tracked_incidents WHERE done=0").fetchall()
        for row in tracked:
            incident_id = row["incident_id"]
            try:
                incident = self.api.get(f"/incidents/{incident_id}")
            except HTTPError as error:
                if error.code == 404:
                    # A demo reset removed the incident and its pending notifications are stale.
                    self.db.execute("UPDATE tracked_incidents SET done=1 WHERE incident_id=?", (incident_id,))
                    self.db.execute("UPDATE deliveries SET state='skipped' WHERE incident_id=? AND state='pending'", (incident_id,))
                else:
                    LOG.warning("Cannot read incident %s (HTTP %s). Will retry.", incident_id, error.code)
            except (URLError, TimeoutError, ValueError) as error:
                LOG.warning("Cannot read incident %s (%s). Will retry.", incident_id, type(error).__name__)
            else:
                if incident["incidentId"] != incident_id or incident["kind"] != "PAYMENT_ERRORS":
                    continue
                try:
                    self.observe(incident)
                except (URLError, TimeoutError, ValueError) as error:
                    LOG.warning("Cannot confirm order or recovery for %s (%s). Will retry.", incident_id, type(error).__name__)

    def observe(self, incident):
        incident_id = incident["incidentId"]
        order_id = str(UUID(incident["targetOrderId"]))
        order = self.api.get(f"/orders/{order_id}")
        if order.get("orderId") != order_id:
            return
        state = order["status"]
        if state == "FAILED":
            self.enqueue(incident, "failure", "on-call", self.on_call)
            contact = self.db.execute("SELECT recipient FROM contacts WHERE order_id=?", (order_id,)).fetchone()
            recipient = contact["recipient"] if contact else self.default_customer
            if recipient:
                self.enqueue(incident, "failure", "customer", recipient)
        if state == "COMPLETED":
            self.db.execute(
                "UPDATE deliveries SET state='skipped' WHERE incident_id=? AND event='failure' "
                "AND audience='customer' AND (state='pending' OR (state='sending' AND due_at<=?))",
                (incident_id, self.clock()),
            )
        self.deliver(incident_id, "failure")

        if state != "COMPLETED" or incident["status"] != "RESOLVED":
            return
        action = self.verified_action(incident)
        if action is None:
            return
        initial = self.db.execute(
            "SELECT audience, recipient, state FROM deliveries WHERE incident_id=? AND event='failure'",
            (incident_id,),
        ).fetchall()
        by_audience = {row["audience"]: row for row in initial}
        on_call = by_audience.get("on-call")
        if on_call is None or on_call["state"] not in ("pending", "sending"):
            recipient = on_call["recipient"] if on_call else self.on_call
            self.enqueue(incident, "resolved", "on-call", recipient, action)
        customer = by_audience.get("customer")
        if customer and customer["state"] == "sent":
            self.enqueue(incident, "resolved", "customer", customer["recipient"], action)
        self.deliver(incident_id, "resolved")
        pending = self.db.execute(
            "SELECT 1 FROM deliveries WHERE incident_id=? AND state IN ('pending', 'sending') LIMIT 1", (incident_id,),
        ).fetchone()
        if not pending:
            self.db.execute("UPDATE tracked_incidents SET done=1 WHERE incident_id=?", (incident_id,))

    def verified_action(self, incident):
        for summary in reversed(incident.get("recoveryActions", [])):
            if summary["status"] != "SUCCEEDED":
                continue
            action_id = str(UUID(summary["recoveryActionId"]))
            action = self.api.get(f"/actions/{action_id}")
            checks = action.get("verification") or {}
            if (action["incidentId"] == incident["incidentId"] and action["targetOrderId"] == incident["targetOrderId"]
                    and action["actionId"] == "CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER"
                    and action["status"] == "SUCCEEDED" and all(checks.get(key) is True for key in VERIFY_FIELDS)):
                return action
        return None

    def enqueue(self, incident, event, audience, recipient, action=None):
        subject, body = render(incident, self.api.base_url, event, audience, action)
        self.db.execute(
            "INSERT OR IGNORE INTO deliveries (incident_id, event, audience, recipient, subject, body) VALUES (?, ?, ?, ?, ?, ?)",
            (incident["incidentId"], event, audience, recipient, subject, body),
        )

    def deliver(self, incident_id, event):
        for audience in ("on-call", "customer"):
            key = (incident_id, event, audience)
            now = self.clock()
            delivery = self.db.execute(
                "UPDATE deliveries SET state='sending', attempts=attempts+1, due_at=? "
                "WHERE incident_id=? AND event=? AND audience=? AND state IN ('pending', 'sending') "
                "AND attempts<? AND due_at<=? RETURNING *",
                (now + CLAIM_SECONDS, *key, MAX_ATTEMPTS, now),
            ).fetchone()
            if delivery is None:
                self.db.execute(
                    "UPDATE deliveries SET state='failed' WHERE incident_id=? AND event=? AND audience=? "
                    "AND state='sending' AND attempts>=? AND due_at<=?",
                    (*key, MAX_ATTEMPTS, now),
                )
                continue
            attempt = delivery["attempts"]
            due = now
            try:
                self.send(delivery)
                state = "sent"
            except (OSError, smtplib.SMTPException) as error:
                temporary = not isinstance(error, smtplib.SMTPResponseException) or 400 <= error.smtp_code < 500
                if isinstance(error, smtplib.SMTPRecipientsRefused):
                    temporary = any(400 <= reply[0] < 500 for reply in error.recipients.values())
                state = "pending" if temporary and attempt < MAX_ATTEMPTS else "failed"
                due = self.clock() + min(2 ** attempt, 60)
                LOG.warning("%s %s %s email attempt %s: %s (%s)",
                            incident_id, event, audience, attempt, state, type(error).__name__)
            self.db.execute(
                "UPDATE deliveries SET state=?, due_at=? "
                "WHERE incident_id=? AND event=? AND audience=? AND state='sending' AND attempts=?",
                (state, due, *key, attempt),
            )
            if state == "sent":
                LOG.info("%s %s email accepted for %s", incident_id, event, audience)


def smtp_sender(host, port, sender):
    def send(delivery):
        message = EmailMessage()
        message["From"], message["To"] = sender, delivery["recipient"]
        message["Subject"] = delivery["subject"]
        message["Date"] = formatdate(usegmt=True)
        identifier = f"{delivery['incident_id']}:{delivery['event']}:{delivery['audience']}"
        message["Message-ID"] = f"<{hashlib.sha256(identifier.encode()).hexdigest()}@agentmesh.test>"
        message.set_content(delivery["body"])
        # close() avoids interpreting a failed SMTP QUIT as a failed message after DATA was accepted.
        with closing(smtplib.SMTP(host, port, timeout=5)) as client:
            client.send_message(message)

    return send


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=Path.home() / ".agentmesh-notifier")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="watch the dashboard using a viewer account")
    run.add_argument("--base-url", default="http://localhost:8080")
    run.add_argument("--viewer", default="viewer")
    run.add_argument("--on-call", required=True, type=email_address)
    run.add_argument("--default-customer", type=email_address, help="demo inbox for orders without an explicit mapping")
    run.add_argument("--smtp-host", default="127.0.0.1")
    run.add_argument("--smtp-port", default=1025, type=int)
    run.add_argument("--from-address", default="agentmesh@example.test", type=email_address)
    register = commands.add_parser("register", help="associate a demo order with a test inbox")
    register.add_argument("order_id", type=UUID)
    register.add_argument("email", type=email_address)
    commands.add_parser("status", help="show delivery state without revealing email addresses")
    args = parser.parse_args()
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    with closing(open_state(args.state_dir)) as db:
        if args.command == "register":
            db.execute("INSERT INTO contacts VALUES (?, ?) ON CONFLICT(order_id) DO UPDATE SET recipient=excluded.recipient",
                       (str(args.order_id), args.email))
            print(f"Test inbox saved for order {args.order_id}.")
            return
        if args.command == "status":
            for row in db.execute("SELECT incident_id, event, audience, state, attempts FROM deliveries ORDER BY rowid"):
                print(*row)
            return

        url = urlsplit(args.base_url)
        if (url.scheme not in ("http", "https") or not url.hostname or url.username or url.password
                or url.query or url.fragment or url.path.rstrip("/")):
            parser.error("--base-url must be the dashboard origin, such as http://localhost:8080")
        if url.scheme == "http" and url.hostname not in ("localhost", "127.0.0.1", "::1"):
            parser.error("Use HTTPS for a non-local dashboard.")
        password = os.environ.get("NOTIFIER_VIEWER_PASSWORD") or getpass.getpass("AgentMesh viewer password: ")
        api = AgentMesh(args.base_url, args.viewer, password)
        try:
            api.get("/auth/me")
            notifier = Notifier(
                db, api, args.on_call, smtp_sender(args.smtp_host, args.smtp_port, args.from_address),
                default_customer=args.default_customer,
            )
        except (URLError, TimeoutError, RuntimeError) as error:
            message = str(error) if isinstance(error, RuntimeError) else f"Cannot connect or sign in ({type(error).__name__})."
            parser.exit(1, message + "\n")
        LOG.info("Watching new Payment Errors incidents at %s", api.base_url)
        try:
            while True:
                notifier.poll()
                time.sleep(2)
        except KeyboardInterrupt:
            return


if __name__ == "__main__":
    main()
