#!/usr/bin/env python3
"""Evaluation: asynchronous trace context MISSING vs PRESERVED across RabbitMQ.

For each mode it injects a payment fault, submits N orders, reconstructs each order's dependency graph and asks the
analysis service for a diagnosis, then measures how well the failure can be attributed to the order.
Needs a running stack. Usage: python evaluation/run_evaluation.py [--orders 5]
"""
import argparse
import json
import os
import statistics
import time
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import httpx

TOKEN = os.environ.get("AGENTMESH_API_TOKEN", "dev-local-token")
URL = {k: os.environ.get(f"{k.upper()}_BASE_URL", d) for k, d in
       dict(order="http://localhost:8081", analysis="http://localhost:8001", payment="http://localhost:8083",
            worker="http://localhost:8084", control="http://localhost:8002").items()}
H = {"Authorization": f"Bearer {TOKEN}"}
http = httpx.Client(timeout=30)


def call(svc, method, path, **kw):
    headers = {**H, **kw.pop("headers", {})}
    r = http.request(method, URL[svc] + path, headers=headers, **kw)
    return r


def causal_path_exists(graph) -> bool:
    """True when a chain of PARENT_CHILD edges links the order service root to the failing payment span."""
    parent = {e["target"]: e["source"] for e in graph["edges"] if e["type"] == "PARENT_CHILD"}
    errors = [n for n in graph["nodes"] if n["service"] == "payment-service" and n["status"] == "ERROR"]
    for n in errors:
        cur, seen = n["id"], set()
        while cur in parent and cur not in seen:
            seen.add(cur)
            cur = parent[cur]
        root = next(x for x in graph["nodes"] if x["id"] == cur)
        if root["service"] == "order-service":
            return True
    return False


def components(graph) -> int:
    """Connected components using only PARENT_CHILD edges (proven causality); correlation edges do not count."""
    adj = defaultdict(set)
    for e in graph["edges"]:
        if e["type"] == "PARENT_CHILD":
            adj[e["source"]].add(e["target"]); adj[e["target"]].add(e["source"])
    seen, count = set(), 0
    for n in graph["nodes"]:
        if n["id"] in seen:
            continue
        count += 1
        stack = [n["id"]]
        while stack:
            cur = stack.pop()
            if cur not in seen:
                seen.add(cur); stack.extend(adj[cur])
    return count


def evidence_for(order, graph, fw):
    def rec(t, src, summary, ref):
        return {"id": str(uuid.uuid4()), "type": t, "source": src, "availability": "AVAILABLE",
                "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"), "data": {"summary": summary, "reference": ref}}
    errs = sorted({f"{n['service']} {n.get('errorCode')}" for n in graph["nodes"] if n["status"] == "ERROR"})
    return [rec("PROCESSING", "order-service", f"order {order['orderId']} status={order['status']} lastError={order.get('lastError')}", "order"),
            rec("PROCESSING", "worker-service", f"failed work state={fw.get('state')} attempt={fw.get('attempt')}", "worker"),
            rec("TRACE", "analysis-service", f"trace {graph['traceId']}: {len(graph['nodes'])} spans; errors: {', '.join(errs)}; graph {graph['completeness']}", "trace")]


def run_mode(preserved: bool, n: int) -> dict:
    assert call("order", "PUT", "/internal/config/trace-propagation", json={"enabled": preserved}).status_code == 200
    call("payment", "PUT", "/internal/faults", json={"mode": "error", "ttlSeconds": 120}, headers={"Idempotency-Key": f"eval-{uuid.uuid4()}"})
    orders = []
    for _ in range(n):
        r = call("order", "POST", "/orders", json={"itemId": "demo-item", "quantity": 1}, headers={"Idempotency-Key": f"eval-{uuid.uuid4()}"})
        orders.append(r.json())
    deadline = time.time() + 90
    while time.time() < deadline and not all(call("order", "GET", f"/orders/{o['orderId']}").json()["status"] == "FAILED" for o in orders):
        time.sleep(1)
    time.sleep(5)  # let span exporters flush
    rows = []
    for o in orders:
        t0 = time.perf_counter()
        graph = call("analysis", "GET", f"/traces/{o['traceId']}/graph").json()
        build_ms = (time.perf_counter() - t0) * 1000
        order = call("order", "GET", f"/orders/{o['orderId']}").json()
        fw = call("worker", "GET", f"/internal/failed-work/{o['orderId']}").json()
        req = {"requestId": str(uuid.uuid4()), "incidentId": str(uuid.uuid4()), "targetOrderId": o["orderId"], "traceIds": [o["traceId"]],
               "evidence": None, "graph": graph, "allowedActionIds": ["CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER"]}
        req["evidence"] = {"incidentId": req["incidentId"], "targetOrderId": o["orderId"], "records": evidence_for(order, graph, fw)}
        d = call("analysis", "POST", "/analysis", json=req, headers={"Idempotency-Key": f"eval-{uuid.uuid4()}"}).json()
        rows.append({"orderId": o["orderId"], "graphComplete": graph["completeness"] == "COMPLETE", "gaps": len(graph["gaps"]),
                     "components": components(graph), "causalPath": causal_path_exists(graph),
                     "correlationEdges": sum(e["type"] == "MESSAGE_CORRELATION" for e in graph["edges"]),
                     "diagnosisAvailable": d["status"] == "AVAILABLE",
                     "causalClaimProven": d["status"] == "AVAILABLE" and "not proven" not in d.get("uncertainty", "") and "Trace context was lost" not in d.get("uncertainty", ""),
                     "actionRecommended": bool(d.get("recommendedAction")), "graphBuildMs": round(build_ms, 1)})
    call("payment", "PUT", "/internal/faults", json={"mode": "none", "ttlSeconds": 1}, headers={"Idempotency-Key": f"eval-{uuid.uuid4()}"})
    pct = lambda k: round(100 * sum(1 for r in rows if r[k]) / len(rows), 1)
    return {"mode": "preserved" if preserved else "missing", "orders": len(rows), "graphCompletePct": pct("graphComplete"),
            "causalPathPct": pct("causalPath"), "causalClaimProvenPct": pct("causalClaimProven"),
            "diagnosisAvailablePct": pct("diagnosisAvailable"), "actionRecommendedPct": pct("actionRecommended"),
            "meanComponents": round(statistics.mean(r["components"] for r in rows), 2),
            "meanGaps": round(statistics.mean(r["gaps"] for r in rows), 2),
            "meanGraphBuildMs": round(statistics.mean(r["graphBuildMs"] for r in rows), 1), "rows": rows}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--orders", type=int, default=5)
    n = ap.parse_args().orders
    token_login = http.post(URL["control"] + "/auth/login", json={"username": "operator", "password": "operator123"}).json()["token"]
    call("control", "POST", "/admin/reset", headers={"Authorization": f"Bearer {token_login}"})
    time.sleep(1)
    try:
        results = [run_mode(False, n), run_mode(True, n)]
    finally:
        call("order", "PUT", "/internal/config/trace-propagation", json={"enabled": True})
    out = Path(__file__).parent / "results"
    out.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (out / f"evaluation-{stamp}.json").write_text(json.dumps(results, indent=2))
    cols = [("graphCompletePct", "Graph COMPLETE (%)"), ("causalPathPct", "Causal path order→payment failure (%)"),
            ("causalClaimProvenPct", "Diagnosis claims proven causality (%)"), ("meanComponents", "Causally disconnected components (mean)"),
            ("meanGaps", "Graph gaps (mean)"), ("meanGraphBuildMs", "Graph build time (ms, mean)")]
    md = [f"# Trace-context evaluation ({stamp}, {n} orders per mode)", "", "| Metric | Context missing | Context preserved |", "|---|---|---|"]
    md += [f"| {label} | {results[0][k]} | {results[1][k]} |" for k, label in cols]
    (out / f"evaluation-{stamp}.md").write_text("\n".join(md) + "\n")
    (out / "latest.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
