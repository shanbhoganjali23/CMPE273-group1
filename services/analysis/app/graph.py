"""Span ingestion and reconstruction of the asynchronous producer-consumer dependency graph.

Only recorded spans become nodes. Parent-child edges come from span parentage (which includes the context carried
inside broker messages). When a consumer starts a new trace (context lost) the link is expressed as a
MESSAGE_CORRELATION edge keyed by eventId and the graph is marked PARTIAL with an explicit gap.
"""
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from agentmesh_common.errors import ApiError
from agentmesh_common.timeutil import det_uuid, iso, now, parse_iso

GRACE = timedelta(seconds=3)
MAX_NODES, MAX_EDGES = 200, 400


def _uuid_or_none(v):
    import uuid
    try:
        return str(uuid.UUID(v)) if v else None
    except ValueError:
        return None


def ingest(db, spans) -> int:
    rows = []
    for s in spans:
        rows.append((s.traceId, s.spanId, s.parentSpanId, s.service, s.operation, s.kind, s.status, _uuid_or_none(s.eventId),
                     _uuid_or_none(s.orderId), s.contextPreserved, s.remoteTraceId, parse_iso(s.startedAt),
                     parse_iso(s.finishedAt), json.dumps(s.attributes)))
    with db.tx() as cur:
        cur.executemany("INSERT INTO spans(trace_id, span_id, parent_span_id, service, operation, kind, status, event_id, order_id, "
                        "context_preserved, remote_trace_id, started_at, finished_at, attributes) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING", rows)
    return len(rows)


def _node(r) -> dict:
    node = {"id": f"{r['trace_id']}:{r['span_id']}", "traceId": r["trace_id"], "spanId": r["span_id"], "service": r["service"],
            "operation": r["operation"][:2048], "kind": r["kind"], "status": r["status"], "startedAt": iso(r["started_at"]),
            "durationMs": max(0, int((r["finished_at"] - r["started_at"]).total_seconds() * 1000))}
    code = (r["attributes"] or {}).get("error.code")
    if code and r["status"] == "ERROR":
        node["errorCode"] = str(code)[:200]
    if r["event_id"]:
        node["eventId"] = str(r["event_id"])
    return node


def list_traces(db, limit: int = 30, order_id: str | None = None) -> list[dict]:
    rows = db.all("""
        SELECT trace_id, min(started_at) AS started, max(finished_at) AS finished, count(*)::int AS spans,
               count(*) FILTER (WHERE status='ERROR')::int AS errors, array_agg(DISTINCT service) AS services,
               (array_agg(operation ORDER BY started_at) FILTER (WHERE parent_span_id IS NULL))[1] AS root,
               (array_agg(order_id::text) FILTER (WHERE order_id IS NOT NULL))[1] AS order_id,
               bool_or(context_preserved IS FALSE AND kind='CONSUMER') AS context_lost
        FROM spans WHERE (%s::uuid IS NULL OR trace_id IN (SELECT trace_id FROM spans WHERE order_id=%s::uuid))
        GROUP BY trace_id ORDER BY min(started_at) DESC LIMIT %s""", (order_id, order_id, max(1, min(limit, 100))))
    return [{"traceId": r["trace_id"].strip(), "startedAt": iso(r["started"]), "durationMs": int((r["finished"] - r["started"]).total_seconds() * 1000),
             "spanCount": r["spans"], "errorCount": r["errors"], "services": sorted(r["services"]), "rootOperation": r["root"],
             "orderId": r["order_id"], "contextLost": bool(r["context_lost"])} for r in rows]


def build_graph(db, trace_id: str) -> dict:
    spans = db.all("SELECT * FROM spans WHERE trace_id=%s ORDER BY started_at", (trace_id,))
    if not spans:
        raise ApiError.not_found("No spans recorded for this trace.")
    event_ids = {s["event_id"] for s in spans if s["event_id"]}
    foreign = []
    if event_ids:
        foreign = db.all("SELECT * FROM spans WHERE event_id = ANY(%s) AND trace_id <> %s", (list(event_ids), trace_id))
        other_traces = {f["trace_id"] for f in foreign}
        if other_traces:
            foreign = db.all("SELECT * FROM spans WHERE trace_id = ANY(%s) ORDER BY started_at", (list(other_traces),))
    all_spans = {(s["trace_id"], s["span_id"]): s for s in spans + foreign}
    gaps: list[str] = []
    truncated = len(all_spans) > MAX_NODES
    ordered = sorted(all_spans.values(), key=lambda s: s["started_at"])[:MAX_NODES]
    keys = {(s["trace_id"], s["span_id"]) for s in ordered}
    nodes = [_node(s) for s in ordered]
    edges, seen = [], set()

    def add_edge(src, tgt, etype, event_id=None):
        eid = det_uuid(src, tgt, etype)
        if eid in seen:
            return
        seen.add(eid)
        e = {"id": eid, "source": src, "target": tgt, "type": etype}
        if event_id:
            e["eventId"] = event_id
        edges.append(e)

    children = defaultdict(list)
    for s in ordered:
        if s["parent_span_id"]:
            children[(s["trace_id"], s["parent_span_id"])].append(s)
            if (s["trace_id"], s["parent_span_id"]) in keys:
                add_edge(f"{s['trace_id']}:{s['parent_span_id']}", f"{s['trace_id']}:{s['span_id']}", "PARENT_CHILD")
            else:
                gaps.append(f"Span {s['service']} '{s['operation']}' references parent {s['parent_span_id']} that was not recorded.")
    producers = defaultdict(list)
    consumers = defaultdict(list)
    for s in ordered:
        if s["event_id"] and s["kind"] == "PRODUCER":
            producers[str(s["event_id"])].append(s)
        elif s["event_id"] and s["kind"] == "CONSUMER":
            consumers[str(s["event_id"])].append(s)
    cutoff = now() - GRACE
    for eid, plist in producers.items():
        clist = consumers.get(eid, [])
        if not clist:
            if max(p["finished_at"] for p in plist) < cutoff:
                gaps.append(f"No consumer span recorded for message {eid}: it was published but is not being processed.")
            continue
        for c in clist:
            if c["context_preserved"] is False or c["trace_id"] != plist[0]["trace_id"]:
                p = plist[0]
                add_edge(f"{p['trace_id']}:{p['span_id']}", f"{c['trace_id']}:{c['span_id']}", "MESSAGE_CORRELATION", eid)
                gaps.append(f"Consumer span for message {eid} started a new trace: trace context was not preserved across "
                            f"the broker, so parentage is unproven (correlated by eventId only).")
    for s in ordered:
        if s["kind"] == "CLIENT" and (s["attributes"] or {}).get("peer.service") and s["finished_at"] < cutoff:
            if not any(c["kind"] == "SERVER" for c in children.get((s["trace_id"], s["span_id"]), [])):
                gaps.append(f"No server span recorded for call '{s['operation']}' to {s['attributes']['peer.service']} "
                            f"(unreachable, down or timed out before it could report).")
    if truncated:
        gaps.append(f"Graph truncated to {MAX_NODES} nodes.")
    gaps = list(dict.fromkeys(gaps))[:100]
    return {"traceId": trace_id, "completeness": "PARTIAL" if gaps else "COMPLETE", "gaps": gaps,
            "nodes": nodes, "edges": edges[:MAX_EDGES]}


def reset(db):
    db.run("DELETE FROM spans")
    db.run("DELETE FROM idempotency")
