"""Evidence collection: logs, metrics, processing state and trace references for an incident (immutable snapshot)."""
import logging
import uuid

from opentelemetry.trace import SpanKind

from agentmesh_common import tracing
from agentmesh_common.errors import ApiError
from agentmesh_common.timeutil import iso, now

log = logging.getLogger("agentmesh.control.evidence")


def record(rtype: str, source: str, summary: str, reference: str, ok: bool = True) -> dict:
    return {"id": str(uuid.uuid4()), "type": rtype, "source": source, "timestamp": iso(now()),
            "data": {"summary": summary[:2048] or "n/a", "reference": reference[:2048]},
            "availability": "AVAILABLE" if ok else "UNAVAILABLE"}


def _try(fn):
    try:
        return fn(), None
    except ApiError as err:
        return None, err
    except Exception as ex:
        return None, ApiError.unavailable(str(ex))


def collect(ctx, kind: str, target: str, snapshot: dict) -> tuple[list[dict], dict | None, str | None]:
    s, c = ctx.s, ctx.client
    records: list[dict] = []
    with tracing.start_span("incident.collect_evidence", SpanKind.INTERNAL, attributes={"agentmesh.order_id": target}):
        order, err = _try(lambda: c.get(s.order_url, f"/orders/{target}", op="evidence.order", peer="order-service"))
        ref = f"order-service:/orders/{target}"
        if order:
            records.append(record("PROCESSING", "order-service",
                f"order {target} status={order['status']} generation={order['reservationGeneration']} attempt={order['attempt']} "
                f"version={order['version']} lastError={order.get('lastError', 'none')}", ref))
        else:
            records.append(record("PROCESSING", "order-service", f"order state unavailable: {err.code}", ref, False))

        fw, err = _try(lambda: c.get(s.worker_url, f"/internal/failed-work/{target}", op="evidence.failed_work", peer="worker-service"))
        ref = f"worker-service:/internal/failed-work/{target}"
        if fw:
            records.append(record("PROCESSING", "worker-service",
                f"failed work state={fw['state']} generation={fw['reservationGeneration']} attempt={fw['attempt']} lastError={fw['lastErrorCode']}", ref))
        elif err and err.status == 404:
            records.append(record("PROCESSING", "worker-service", "worker has no failed work recorded for this order (not yet processed or succeeded)", ref))
        else:
            records.append(record("PROCESSING", "worker-service", f"failed-work lookup unavailable: {err.code}", ref, False))

        pay, err = _try(lambda: c.get(s.payment_url, f"/internal/payments/{target}", op="evidence.payment", peer="payment-service"))
        ref = f"payment-service:/internal/payments/{target}"
        if pay:
            records.append(record("PROCESSING", "payment-service", f"payment {pay['paymentId']} status={pay['status']} recorded for the order", ref))
        elif err and err.status == 404:
            records.append(record("PROCESSING", "payment-service", "no payment recorded for the order (an in-flight attempt cannot be excluded)", ref))
        else:
            records.append(record("PROCESSING", "payment-service", f"payment lookup unavailable: {err.code}", ref, False))

        res, err = _try(lambda: c.get(s.inventory_url, f"/internal/orders/{target}/reservations", op="evidence.reservations", peer="inventory-service"))
        ref = f"inventory-service:/internal/orders/{target}/reservations"
        if res is not None:
            text = ", ".join(f"generation {r['reservationGeneration']} {r['status']}" for r in res) or "none"
            records.append(record("PROCESSING", "inventory-service", f"reservations: {text}", ref))
        else:
            records.append(record("PROCESSING", "inventory-service", f"reservation lookup unavailable: {err.code}", ref, False))

        p = snapshot.get("payment")
        if p:
            records.append(record("METRIC", "payment-service",
                f"payment last {p['windowSeconds']}s: requests={p['requests']} errors={p['errors']} p95LatencyMs={p['p95LatencyMs']} "
                f"fault={p['fault']['mode']}", "payment-service:/internal/stats"))
        else:
            records.append(record("METRIC", "payment-service", "payment metrics unavailable", "payment-service:/internal/stats", False))
        q, w = snapshot.get("queues"), snapshot.get("worker")
        if q:
            qp = q["orders.process"]
            parts = [f"queue orders.process ready={qp['ready']} consumers={qp['consumers']}" + (f" backlog={qp['ready']}" if qp["ready"] else ""),
                     f"orders.retry ready={q['orders.retry']['ready']}", f"orders.dlq ready={q['orders.dlq']['ready']}"]
            if w and w["fault"]["mode"] == "pause":
                parts.append("worker consumer paused by controlled fault")
            records.append(record("METRIC", "rabbitmq", "; ".join(parts), "rabbitmq:orders.process"))
        else:
            records.append(record("METRIC", "rabbitmq", "queue metrics unavailable", "rabbitmq:orders.process", False))
        for svc in snapshot.get("services", []):
            if svc["status"] == "DOWN":
                records.append(record("METRIC", f"health:{svc['name']}", f"{svc['name']} is DOWN: {svc.get('detail', 'readiness probe failed')}",
                                      f"{svc['name']}:/health/ready"))
        ups = [x["name"] for x in snapshot.get("services", []) if x["status"] == "UP"]
        records.append(record("METRIC", "health:platform", f"readiness UP for: {', '.join(ups) or 'none'}", "control-service:/platform/overview"))

        for name, base in (("order-service", s.order_url), ("worker-service", s.worker_url), ("payment-service", s.payment_url)):
            logs, err = _try(lambda b=base: c.get(b, "/internal/logs", params={"orderId": target, "limit": 6}, op=f"evidence.logs.{name}", peer=name))
            ref = f"{name}:/internal/logs?orderId={target}"
            if logs is not None:
                lines = [f"[{r['level']}] {r['message']}" for r in logs["records"]]
                records.append(record("LOG", name, f"{len(lines)} recent log line(s): " + " | ".join(lines[-4:]) if lines else "no log lines mention this order", ref))
            else:
                records.append(record("LOG", name, f"logs unavailable: {err.code}", ref, False))

        graph = None
        trace_id = (order or {}).get("activeTraceId") or (order or {}).get("traceId")
        if trace_id:
            graph, err = _try(lambda: c.get(s.analysis_url, f"/traces/{trace_id}/graph", op="evidence.trace_graph", peer="analysis-service"))
            ref = f"analysis-service:/traces/{trace_id}/graph"
            if graph:
                errs = [n for n in graph["nodes"] if n.get("status") == "ERROR"]
                summary = f"trace {trace_id}: {len(graph['nodes'])} spans, {len(errs)} error span(s), graph {graph['completeness']}"
                if errs:
                    summary += "; errors: " + ", ".join(sorted({f"{n['service']} {n.get('errorCode', 'error')}" for n in errs}))
                if graph["gaps"]:
                    summary += "; gaps: " + " / ".join(graph["gaps"][:2])
                records.append(record("TRACE", "analysis-service", summary, ref))
            else:
                records.append(record("TRACE", "analysis-service", f"trace graph unavailable: {err.code}", ref, False))
    return records[:100], graph, trace_id
