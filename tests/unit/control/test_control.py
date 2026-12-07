import time
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import evidence, main, pipeline, users
from app.catalog import ALLOWED_BY_KIND, CATALOG
from app.recovery import Recovery
from agentmesh_common import tracing
from agentmesh_common.errors import ApiError


class Req:
    def __init__(self, token):
        self.headers = {"authorization": f"Bearer {token}"} if token else {}


def make():
    return users.Users("op:pw:approver,view:pw2:viewer", "secret", "svc-token")


def test_login_and_token_roundtrip():
    u = make()
    s = u.login("op", "pw")
    assert u.authenticate(Req(s["token"])) == {"name": "op", "role": "approver"}


def test_bad_password_and_tampered_token_rejected():
    u = make()
    with pytest.raises(ApiError):
        u.login("op", "nope")
    tok = u.login("view", "pw2")["token"]
    with pytest.raises(ApiError):
        u.authenticate(Req(tok[:-3] + "abc"))
    with pytest.raises(ApiError):
        u.authenticate(Req(None))


def test_service_token_is_not_an_approver():
    u = make()
    p = u.authenticate(Req("svc-token"))
    assert p["role"] == "service"

    class R:
        class state:
            principal = p
    with pytest.raises(ApiError) as e:
        users.require_approver(R)
    assert e.value.status == 403


def test_expired_session_rejected(monkeypatch):
    monkeypatch.setattr(users, "TTL", -10)
    u = make()
    with pytest.raises(ApiError):
        u.authenticate(Req(u.login("op", "pw")["token"]))


def test_policy_allows_at_most_one_catalogue_action_per_kind():
    assert all(len(v) <= 1 and set(v) <= set(CATALOG) for v in ALLOWED_BY_KIND.values())
    assert all(a["requiresApproval"] for a in CATALOG.values())


def test_analysis_settings_require_approver(monkeypatch):
    monkeypatch.setattr(tracing, "start_span", lambda *args, **kwargs: nullcontext())
    downstream = Mock()
    downstream.get.return_value = {"mode": "rules", "llmModelId": "test-llm"}
    downstream.put.return_value = {"mode": "llm", "llmModelId": "test-llm"}
    monkeypatch.setattr(main.app.state, "ctx", SimpleNamespace(s=main.settings, client=downstream), raising=False)
    client = TestClient(main.app)
    path = "/settings/analysis"
    assert client.get(path).status_code == 401
    viewer = {"Authorization": "Bearer " + main.USERS.issue("viewer@example.com", "viewer")["token"]}
    assert client.get(path, headers=viewer).status_code == 403
    assert client.put(path, headers=viewer, json={"mode": "llm"}).status_code == 403
    downstream.get.assert_not_called()
    downstream.put.assert_not_called()

    approver = {"Authorization": "Bearer " + main.USERS.issue("operator@example.com", "approver")["token"]}
    assert client.get(path, headers=approver).json()["mode"] == "rules"
    assert client.put(path, headers=approver, json={"mode": "llm"}).json()["mode"] == "llm"
    downstream.put.assert_called_once_with(main.settings.analysis_url, "/internal/analysis-mode",
                                           op="analysis.mode.set", peer="analysis-service", json={"mode": "llm"})


def test_payment_recovery_explains_worker_blocker_and_links_follow_up(monkeypatch):
    incident_id, order_id, backlog_id = uuid4(), uuid4(), uuid4()
    db = Mock()
    poller = Mock()
    queue = {"ready": 1, "consumers": 0}
    fault = {"mode": "pause"}
    ctx = SimpleNamespace(db=db, poller=poller, s=SimpleNamespace(order_url="http://order"),
                          snapshot={"queues": {"orders.process": queue}, "worker": {"fault": fault}})
    ctx.recovery = Recovery(ctx)
    monkeypatch.setattr(main.app.state, "ctx", ctx, raising=False)
    path = f"/incidents/{incident_id}/recovery-blocker"
    token = main.USERS.issue("viewer@example.com", "viewer")["token"]
    client = TestClient(main.app)
    assert client.get(path).status_code == 401
    client.headers["Authorization"] = f"Bearer {token}"

    poller.get.return_value = {"status": "PROCESSING"}
    db.one.side_effect = [{"target_order_id": order_id, "action_status": "VERIFYING"}, None,
                          {"target_order_id": order_id, "action_status": "FAILED"}, {"incident_id": backlog_id},
                          {"target_order_id": order_id, "action_status": "FAILED"},
                          {"target_order_id": order_id, "action_status": "FAILED"}]
    assert client.get(path).json() == {"blocker": {
        "waitingMessages": 1, "consumerCount": 0, "relatedIncidentId": None,
    }}
    assert client.get(path).json() == {"blocker": {
        "waitingMessages": 1, "consumerCount": 0, "relatedIncidentId": str(backlog_id),
    }}
    assert db.one.call_args.args[1] == (str(order_id),)

    poller.get.return_value = {"status": "COMPLETED"}
    assert client.get(path).json() == {"blocker": None}
    fault["mode"] = "none"
    assert client.get(path).json() == {"blocker": None}
    assert db.one.call_count == 6


def test_backlog_evidence_reads_current_retry_trace(monkeypatch):
    monkeypatch.setattr(tracing, "start_span", lambda *args, **kwargs: nullcontext())
    target, original_trace, retry_trace = str(uuid4()), "a" * 32, "b" * 32
    order = {"status": "PROCESSING", "reservationGeneration": 1, "attempt": 1, "version": 3,
             "traceId": original_trace, "activeTraceId": retry_trace}
    graph = {"traceId": retry_trace, "nodes": [], "gaps": ["No consumer span"], "completeness": "PARTIAL"}

    def get(base, path, **kwargs):
        if path == f"/orders/{target}":
            return order
        if path == f"/traces/{retry_trace}/graph":
            return graph
        raise ApiError.not_found()

    records, collected_graph, trace_id = evidence.collect(
        SimpleNamespace(s=main.settings, client=SimpleNamespace(get=get)), "QUEUE_BACKLOG", target, {},
    )
    assert trace_id == retry_trace and collected_graph is graph
    assert any(r["type"] == "TRACE" and r["data"]["reference"].endswith(f"/{retry_trace}/graph") for r in records)


@pytest.mark.parametrize("analysis_unavailable", [False, True])
def test_stalled_backlog_gets_approval_proposal_even_without_diagnosis_recommendation(monkeypatch, analysis_unavailable):
    iid, order_id = str(uuid4()), str(uuid4())
    db = Mock()
    db.one.return_value = {"kind": "QUEUE_BACKLOG", "status": "ANALYZING", "target_order_id": order_id}
    db.tx.side_effect = lambda: nullcontext(Mock())
    client = Mock()
    if analysis_unavailable:
        client.post.side_effect = ApiError.unavailable("Analysis is down")
    else:
        client.post.return_value = {"incidentId": iid, "status": "AVAILABLE", "graphCompleteness": "COMPLETE",
                                    "probableCause": "Payment failed on the original trace."}
    poller = Mock()
    poller.get.return_value = {"status": "PROCESSING"}
    ctx = SimpleNamespace(db=db, poller=poller, client=client,
                          s=SimpleNamespace(order_url="http://order", analysis_url="http://analysis", analysis_timeout=5),
                          snapshot={"queues": {"orders.process": {"ready": 1, "consumers": 0}},
                                    "worker": {"fault": {"mode": "pause"}}})
    ctx.recovery = Recovery(ctx)
    monkeypatch.setattr(ctx.recovery, "propose", Mock())
    monkeypatch.setattr(pipeline, "add_timeline", Mock())

    graph = {"completeness": "COMPLETE"}
    pipeline.Pipeline(ctx).analyze(iid, {"records": []}, graph, "a" * 32, "test")
    ctx.recovery.propose.assert_called_once_with(iid, "RESUME_WORKER_CONSUMER", order_id, "policy")

    ctx.recovery.propose.reset_mock()
    poller.get.return_value = {"status": "COMPLETED"}
    pipeline.Pipeline(ctx).analyze(iid, {"records": []}, graph, "a" * 32, "test")
    ctx.recovery.propose.assert_not_called()
