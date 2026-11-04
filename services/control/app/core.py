"""Shared context and (de)serialisation helpers for the control service."""
import json
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx

from agentmesh_common.errors import ApiError
from agentmesh_common.timeutil import iso

log = logging.getLogger("agentmesh.control")
MAX_TIMELINE = 100


class Poller:
    """Untraced HTTP client for the periodic detector (keeps polling noise out of the trace store)."""

    def __init__(self, token: str):
        self.http = httpx.Client(timeout=httpx.Timeout(2.5, connect=1.0), headers={"Authorization": f"Bearer {token}"})

    def get(self, url: str):
        r = self.http.get(url)
        r.raise_for_status()
        return r.json()


class Ctx:
    def __init__(self, db, client, settings, poller):
        self.db, self.client, self.s, self.poller = db, client, settings, poller
        self.pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="control")
        self.snapshot: dict = {}
        self.detector = None
        self.recovery = None
        self.pipeline = None


def add_timeline(cur, incident_id: str, event: str):
    cur.execute("SELECT count(*)::int AS n FROM incident_timeline WHERE incident_id=%s", (incident_id,))
    if cur.fetchone()["n"] < MAX_TIMELINE:
        cur.execute("INSERT INTO incident_timeline(incident_id, event) VALUES (%s,%s)", (incident_id, event[:2048]))


def set_incident_status(cur, incident_id: str, status: str, event: str | None = None):
    cur.execute("UPDATE incidents SET status=%s, version=version+1, updated_at=now(), "
                "resolved_at = CASE WHEN %s='RESOLVED' THEN now() ELSE resolved_at END WHERE incident_id=%s",
                (status, status, incident_id))
    if event:
        add_timeline(cur, incident_id, event)


def action_view(row, audit=None) -> dict:
    out = {"recoveryActionId": str(row["recovery_action_id"]), "incidentId": str(row["incident_id"]), "actionId": row["action_id"],
           "targetOrderId": str(row["target_order_id"]), "status": row["status"], "version": row["version"]}
    if row["approver"]:
        out["approverIdentity"] = row["approver"]
    if row["verification"]:
        out["verification"] = row["verification"]
    out["createdAt"], out["updatedAt"], out["proposedBy"] = iso(row["created_at"]), iso(row["updated_at"]), row["proposed_by"]
    if audit is not None:
        out["audit"] = audit
    return out


def audit_rows(db, action_id: str) -> list[dict]:
    rows = db.all("SELECT * FROM action_audit WHERE recovery_action_id=%s ORDER BY id", (action_id,))
    return [{"timestamp": iso(r["ts"]), "kind": r["kind"], "step": r["step"], "outcome": r["outcome"], "detail": r["detail"]} for r in rows]


def incident_view(db, row, detail: bool = True) -> dict:
    tl = db.all("SELECT ts, event FROM incident_timeline WHERE incident_id=%s ORDER BY id LIMIT %s", (row["incident_id"], MAX_TIMELINE))
    out = {"incidentId": str(row["incident_id"]), "targetOrderId": str(row["target_order_id"]), "status": row["status"],
           "version": row["version"], "evidence": row["evidence"],
           "timeline": [{"timestamp": iso(t["ts"]), "event": t["event"]} for t in tl]}
    if row["diagnosis"]:
        out["diagnosis"] = row["diagnosis"]
    out.update(kind=row["kind"], correlationKey=row["correlation_key"], alertCount=row["alert_count"],
               createdAt=iso(row["created_at"]), updatedAt=iso(row["updated_at"]))
    if row["resolved_at"]:
        out["resolvedAt"] = iso(row["resolved_at"])
    if detail:
        actions = db.all("SELECT * FROM recovery_actions WHERE incident_id=%s ORDER BY created_at", (row["incident_id"],))
        out["recoveryActions"] = [action_view(a) for a in actions]
    return out
