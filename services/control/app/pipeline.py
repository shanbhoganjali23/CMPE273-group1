"""Incident lifecycle: de-duplicated opening, evidence snapshot, AI analysis, policy-validated action proposal."""
import json
import logging
import uuid
from datetime import timedelta

from opentelemetry.trace import SpanKind

from agentmesh_common import tracing
from agentmesh_common.errors import ApiError
from agentmesh_common.timeutil import iso, now
from . import evidence
from .catalog import ALLOWED_BY_KIND, KIND_TITLES
from .core import add_timeline, set_incident_status

log = logging.getLogger("agentmesh.control.pipeline")
REPEAT_NOTE_EVERY = timedelta(seconds=30)


class Pipeline:
    def __init__(self, ctx):
        self.ctx = ctx

    def open_or_bump(self, kind: str, key: str, target: str, headline: str):
        """Returns (incident_id, created). Repeated alerts for the same ongoing failure never create a new incident."""
        iid = str(uuid.uuid4())
        with self.ctx.db.tx() as cur:
            cur.execute("INSERT INTO incidents(incident_id, kind, correlation_key, target_order_id, status, evidence) "
                        "VALUES (%s,%s,%s,%s,'OPEN',%s) ON CONFLICT (correlation_key) WHERE status <> 'RESOLVED' DO NOTHING RETURNING incident_id",
                        (iid, kind, key, target, json.dumps({"incidentId": iid, "targetOrderId": target, "records": []})))
            if cur.fetchone():
                add_timeline(cur, iid, f"Incident opened: {KIND_TITLES[kind]}. {headline}")
                log.warning("incident %s opened (%s) for order %s", iid, kind, target, extra={"order_id": target})
                return iid, True
            cur.execute("SELECT incident_id, last_alert_at, alert_count FROM incidents WHERE correlation_key=%s AND status <> 'RESOLVED' FOR UPDATE", (key,))
            row = cur.fetchone()
            cur.execute("UPDATE incidents SET alert_count=alert_count+1, last_alert_at=now() WHERE incident_id=%s", (row["incident_id"],))
            if now() - row["last_alert_at"] >= REPEAT_NOTE_EVERY:
                add_timeline(cur, str(row["incident_id"]), f"Alert repeated ({row['alert_count'] + 1} total): same ongoing failure, no new incident created.")
            return str(row["incident_id"]), False

    def run(self, incident_id: str):
        ctx = self.ctx
        try:
            row = ctx.db.one("SELECT * FROM incidents WHERE incident_id=%s", (incident_id,))
            kind, target = row["kind"], str(row["target_order_id"])
            with tracing.start_span(f"incident.process {kind}", SpanKind.INTERNAL, attributes={"agentmesh.order_id": target}):
                records, graph, trace_id = evidence.collect(ctx, kind, target, ctx.snapshot)
                ev = {"incidentId": incident_id, "targetOrderId": target, "records": records}
                with ctx.db.tx() as cur:
                    # evidence is immutable: written exactly once while the record list is still empty
                    cur.execute("UPDATE incidents SET evidence=%s WHERE incident_id=%s AND jsonb_array_length(evidence->'records')=0",
                                (json.dumps(ev), incident_id))
                    set_incident_status(cur, incident_id, "ANALYZING",
                                        f"Evidence collected: {len(records)} record(s), {sum(r['availability'] == 'UNAVAILABLE' for r in records)} unavailable. Requesting AI diagnosis.")
                self.analyze(incident_id, ev, graph, trace_id, f"analysis:{incident_id}:1")
        except Exception:
            log.exception("incident pipeline failed for %s", incident_id)

    def analyze(self, incident_id: str, ev: dict, graph: dict | None, trace_id: str | None, key: str):
        ctx = self.ctx
        row = ctx.db.one("SELECT kind, status, target_order_id FROM incidents WHERE incident_id=%s", (incident_id,))
        kind, target = row["kind"], str(row["target_order_id"])
        diagnosis = None
        if not graph or not trace_id:
            diagnosis = self._unavailable(incident_id, "INSUFFICIENT_EVIDENCE", "No recorded trace spans were available for the incident's order.")
        else:
            req = {"requestId": str(uuid.uuid4()), "incidentId": incident_id, "targetOrderId": target, "traceIds": [trace_id],
                   "evidence": ev, "graph": graph, "allowedActionIds": ALLOWED_BY_KIND[kind]}
            try:
                diagnosis = ctx.client.post(ctx.s.analysis_url, "/analysis", op="analysis.diagnose", peer="analysis-service", key=key,
                                            json=req, read_timeout=float(ctx.s.analysis_timeout))
                if diagnosis.get("incidentId") != incident_id or diagnosis.get("status") not in ("AVAILABLE", "UNAVAILABLE"):
                    raise ApiError.invalid_output("Analysis response did not match the request.")
            except ApiError as err:
                reason = {"DEADLINE_EXCEEDED": "DEADLINE_EXCEEDED", "INVALID_OUTPUT": "INVALID_OUTPUT"}.get(err.code, "PROVIDER_UNAVAILABLE")
                diagnosis = self._unavailable(incident_id, reason, f"Analysis integration failed: {err.message}")
        with ctx.db.tx() as cur:
            cur.execute("UPDATE incidents SET diagnosis=%s, updated_at=now() WHERE incident_id=%s AND status <> 'RESOLVED'",
                        (json.dumps(diagnosis), incident_id))
            if diagnosis["status"] == "AVAILABLE":
                add_timeline(cur, incident_id, f"AI diagnosis available (graph {diagnosis['graphCompleteness']}): {diagnosis['probableCause'][:160]}")
            else:
                add_timeline(cur, incident_id, f"AI diagnosis unavailable ({diagnosis['reasonCode']}): {diagnosis['message'][:160]}")
        rec = diagnosis.get("recommendedAction") if diagnosis["status"] == "AVAILABLE" else None
        proposed_by = "ai-recommendation"
        if (not rec and kind == "QUEUE_BACKLOG" and row["status"] in ("OPEN", "ANALYZING")
                and ctx.recovery.paused_worker_queue(target)):
            rec = {"actionId": "RESUME_WORKER_CONSUMER", "targetOrderId": target}
            proposed_by = "policy"
        if rec:
            try:
                ctx.recovery.propose(incident_id, rec["actionId"], rec["targetOrderId"], proposed_by)
            except ApiError as err:
                with ctx.db.tx() as cur:
                    add_timeline(cur, incident_id, f"Recommended action rejected by policy: {err.message}")
        elif diagnosis["status"] == "AVAILABLE":
            with ctx.db.tx() as cur:
                add_timeline(cur, incident_id, "No catalogue action was recommended; operator intervention is required.")

    @staticmethod
    def _unavailable(incident_id, reason, message):
        return {"diagnosisId": str(uuid.uuid4()), "incidentId": incident_id, "status": "UNAVAILABLE", "reasonCode": reason,
                "message": message[:2048], "graphCompleteness": "PARTIAL", "durationMs": 0}

    def reanalyze(self, incident_id: str):
        """Operator-triggered retry of the diagnosis using the stored (immutable) evidence and a fresh graph."""
        ctx = self.ctx
        row = ctx.db.one("SELECT * FROM incidents WHERE incident_id=%s", (incident_id,))
        if row is None:
            raise ApiError.not_found("Incident not found.")
        if row["status"] == "RESOLVED":
            raise ApiError.conflict("Incident is resolved.", "INCIDENT_RESOLVED")
        trace_id = next((r["data"]["reference"].split("/")[-2] for r in row["evidence"]["records"]
                         if r["type"] == "TRACE" and r["availability"] == "AVAILABLE"), None)
        graph = None
        if trace_id:
            try:
                graph = ctx.client.get(ctx.s.analysis_url, f"/traces/{trace_id}/graph", op="analysis.graph", peer="analysis-service")
            except ApiError:
                graph = None
        with ctx.db.tx() as cur:
            add_timeline(cur, incident_id, "Operator requested a new AI diagnosis.")
        self.analyze(incident_id, row["evidence"], graph, trace_id, f"analysis:{incident_id}:{uuid.uuid4()}")
