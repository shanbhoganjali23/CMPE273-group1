import json
import uuid
from unittest.mock import Mock

import httpx
import pytest

from app import analyzer
from app.schemas import AnalysisRequest

TARGET, INC = str(uuid.uuid4()), str(uuid.uuid4())
T = "a" * 32


def node(i, service, kind="SERVER", status="OK", code=None, dur=10, op="op"):
    n = {"id": f"{T}:{i:016x}", "traceId": T, "spanId": f"{i:016x}", "service": service, "operation": op, "kind": kind, "status": status, "durationMs": dur}
    if code:
        n["errorCode"] = code
    return n


def edge(a, b, t="PARENT_CHILD"):
    return {"id": str(uuid.uuid4()), "source": f"{T}:{a:016x}", "target": f"{T}:{b:016x}", "type": t}


def request(nodes, edges, gaps=(), records=None, allowed=("CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER",)):
    rec = records or [{"id": str(uuid.uuid4()), "type": "METRIC", "source": "payment-service", "availability": "AVAILABLE",
                       "timestamp": "2026-01-01T00:00:00.000Z", "data": {"summary": "payment errors=3", "reference": "p"}}]
    return AnalysisRequest(**{"requestId": str(uuid.uuid4()), "incidentId": INC, "targetOrderId": TARGET, "traceIds": [T],
        "evidence": {"incidentId": INC, "targetOrderId": TARGET, "records": rec},
        "graph": {"traceId": T, "completeness": "PARTIAL" if gaps else "COMPLETE", "gaps": list(gaps), "nodes": nodes, "edges": edges},
        "allowedActionIds": list(allowed)})


CHAIN_NODES = [node(1, "order-service"), node(2, "order-service", "PRODUCER"), node(3, "worker-service", "CONSUMER"),
               node(4, "payment-service", status="ERROR", code="PAYMENT_FAULT_INJECTED")]
CHAIN_EDGES = [edge(1, 2), edge(2, 3), edge(3, 4)]


def test_rules_attribute_payment_failure_with_proven_path():
    r = request(CHAIN_NODES, CHAIN_EDGES)
    d = analyzer.run_analysis(analyzer.ChaosProvider(analyzer.RulesProvider()), r)
    assert d["status"] == "AVAILABLE" and "broker" in d["probableCause"] and "payment" in d["probableCause"].lower()
    assert d["recommendedAction"] == {"actionId": "CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER", "targetOrderId": TARGET, "reason": d["recommendedAction"]["reason"]}
    assert set(d["evidenceIds"]) <= {x.id for x in r.evidence.records}


def test_rules_flag_unproven_attribution_when_context_lost():
    gap = "Consumer span for message x started a new trace: trace context was not preserved across the broker, so parentage is unproven"
    r = request(CHAIN_NODES[2:], [edge(3, 4)], gaps=[gap])
    d = analyzer.run_analysis(analyzer.ChaosProvider(analyzer.RulesProvider()), r)
    assert d["status"] == "AVAILABLE" and "hypothesis" in d["uncertainty"] and d["graphCompleteness"] == "PARTIAL"


def test_rules_diagnose_missing_consumer_as_stopped_consumer():
    r = request([node(1, "order-service"), node(2, "order-service", "PRODUCER")], [edge(1, 2)],
                gaps=["No consumer span recorded for message m: it was published but is not being processed."], allowed=("RESUME_WORKER_CONSUMER",))
    d = analyzer.run_analysis(analyzer.ChaosProvider(analyzer.RulesProvider()), r)
    assert d["recommendedAction"]["actionId"] == "RESUME_WORKER_CONSUMER"


def test_backlog_diagnosis_uses_queue_evidence_when_original_trace_has_payment_errors():
    queue_id = str(uuid.uuid4())
    queue_record = {"id": queue_id, "type": "METRIC", "source": "rabbitmq", "availability": "AVAILABLE",
                    "timestamp": "2026-01-01T00:00:00.000Z",
                    "data": {"summary": "queue orders.process ready=1 consumers=0 backlog=1; worker consumer paused by controlled fault",
                             "reference": "rabbitmq:orders.process"}}
    req = request(CHAIN_NODES, CHAIN_EDGES, records=[queue_record], allowed=("RESUME_WORKER_CONSUMER",))
    diagnosis = analyzer.run_analysis(analyzer.RulesProvider(), req)
    assert diagnosis["status"] == "AVAILABLE"
    assert diagnosis["recommendedAction"]["actionId"] == "RESUME_WORKER_CONSUMER"
    assert diagnosis["evidenceIds"] == [queue_id]
    assert "earlier attempt" in diagnosis["uncertainty"]


def test_no_recommendation_when_action_not_allowed():
    d = analyzer.run_analysis(analyzer.ChaosProvider(analyzer.RulesProvider()), request(CHAIN_NODES, CHAIN_EDGES, allowed=()))
    assert d["status"] == "AVAILABLE" and "recommendedAction" not in d


def test_insufficient_evidence_when_nothing_available():
    rec = [{"id": str(uuid.uuid4()), "type": "LOG", "source": "x", "availability": "UNAVAILABLE", "timestamp": "2026-01-01T00:00:00.000Z",
            "data": {"summary": "n/a", "reference": "r"}}]
    d = analyzer.run_analysis(analyzer.ChaosProvider(analyzer.RulesProvider()), request(CHAIN_NODES, CHAIN_EDGES, records=rec))
    assert d["status"] == "UNAVAILABLE" and d["reasonCode"] == "INSUFFICIENT_EVIDENCE"


@pytest.mark.parametrize("mode,reason", [("invalid", "INVALID_OUTPUT"), ("timeout", "DEADLINE_EXCEEDED"), ("unavailable", "PROVIDER_UNAVAILABLE")])
def test_provider_failures_become_explicit_unavailable_diagnoses(mode, reason):
    p = analyzer.ChaosProvider(analyzer.RulesProvider())
    p.set(mode, 5)
    d = analyzer.run_analysis(p, request(CHAIN_NODES, CHAIN_EDGES))
    assert d["status"] == "UNAVAILABLE" and d["reasonCode"] == reason and p.faults.remaining == 3  # two bounded attempts


def test_transient_provider_failure_is_retried():
    p = analyzer.ChaosProvider(analyzer.RulesProvider())
    p.set("timeout", 1)
    assert analyzer.run_analysis(p, request(CHAIN_NODES, CHAIN_EDGES))["status"] == "AVAILABLE"


@pytest.mark.parametrize("mutate", [
    lambda o, ids: {**o, "evidenceIds": ["unknown"]},
    lambda o, ids: {**o, "evidenceIds": []},
    lambda o, ids: {**o, "evidenceIds": [ids[0], ids[0]]},
    lambda o, ids: {**o, "probableCause": ""},
    lambda o, ids: {**o, "recommendedAction": {"actionId": "DROP_DATABASE", "targetOrderId": TARGET, "reason": "x"}},
    lambda o, ids: {**o, "recommendedAction": {"actionId": "CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER", "targetOrderId": str(uuid.uuid4()), "reason": "x"}},
    lambda o, ids: {**o, "recommendedAction": {"actionId": "RESUME_WORKER_CONSUMER", "targetOrderId": TARGET, "reason": "x"}},
])
def test_output_validation_rejects_unsafe_or_fabricated_output(mutate):
    r = request(CHAIN_NODES, CHAIN_EDGES)
    good = analyzer.RulesProvider().diagnose(r)
    with pytest.raises(analyzer.InvalidOutput):
        analyzer.validate_output(mutate(good, [x.id for x in r.evidence.records]), r)


def test_groq_sends_compact_graph_and_validates_diagnosis(monkeypatch):
    monkeypatch.setenv("ANALYSIS_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    req = request(CHAIN_NODES, CHAIN_EDGES)
    answer = analyzer.RulesProvider().diagnose(req)

    def mock_post(url, *, headers, **kwargs):
        assert url == "https://api.groq.com/openai/v1/chat/completions"
        assert headers == {"Authorization": "Bearer test-key"}
        payload = kwargs["json"]
        assert payload["model"] == "openai/gpt-oss-20b"
        assert payload["reasoning_effort"] == "low"
        assert payload["max_completion_tokens"] == 768
        assert payload["response_format"]["json_schema"]["strict"] is True
        context = json.loads(payload["messages"][1]["content"])
        assert context["graph"]["edges"] == [[1, 2, "PARENT_CHILD"], [2, 3, "PARENT_CHILD"], [3, 4, "PARENT_CHILD"]]
        assert context["evidence"][0]["id"] == req.evidence.records[0].id
        return response

    response = httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}]})
    monkeypatch.setattr(analyzer.httpx, "post", mock_post)
    result = analyzer.run_analysis(analyzer.configured_llm(), req)
    assert result["status"] == "AVAILABLE"
    assert result["modelId"] == "openai/gpt-oss-20b"
    assert result["recommendedAction"] == answer["recommendedAction"]


def test_groq_quota_error_does_not_retry(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    calls = []

    def mock_post(*args, **kwargs):
        calls.append(args)
        return httpx.Response(429, headers={"retry-after": "60"})

    monkeypatch.setattr(analyzer.httpx, "post", mock_post)
    provider = analyzer.ChaosProvider(analyzer.GroqProvider())
    result = analyzer.run_analysis(provider, request(CHAIN_NODES, CHAIN_EDGES))
    assert result["reasonCode"] == "PROVIDER_UNAVAILABLE"
    assert len(calls) == 1


def test_groq_compacts_long_retry_trace_and_sends_backlog_evidence(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    nodes = [node(1, "control-service", "INTERNAL", op="recovery.execute"),
             node(2, "order-service", "PRODUCER", op="order.publish order.created")]
    edges = [edge(1, 2)]
    for number in range(3, 145, 2):
        nodes.extend((node(number, "control-service", "CLIENT", op="verify.order"),
                      node(number + 1, "order-service", "SERVER", op="GET /orders/{orderId}")))
        edges.extend((edge(1, number), edge(number, number + 1)))
    record_id = str(uuid.uuid4())
    queue_record = {"id": record_id, "type": "METRIC", "source": "rabbitmq", "availability": "AVAILABLE",
                    "timestamp": "2026-01-01T00:00:00Z",
                    "data": {"summary": "queue orders.process ready=1 consumers=0; worker consumer paused",
                             "reference": "rabbitmq:orders.process"}}
    gaps = ["No consumer span recorded for message on orders.process."]
    req = request(nodes, edges, gaps=gaps, records=[queue_record], allowed=("RESUME_WORKER_CONSUMER",))
    answer = analyzer.RulesProvider().diagnose(req)

    def mock_post(url, **kwargs):
        context = kwargs["json"]["messages"][1]["content"]
        assert len(context.encode("utf-8")) <= analyzer.GroqProvider.context_bytes
        payload = json.loads(context)
        graph = payload["graph"]
        assert graph["excerpt"] and graph["gaps"] == gaps
        assert [span[0] for span in graph["spans"]] == [1, 2]
        assert graph["edges"] == [[1, 2, "PARENT_CHILD"]]
        assert payload["evidence"][0]["id"] == record_id
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}]})

    call = Mock(side_effect=mock_post)
    monkeypatch.setattr(analyzer.httpx, "post", call)
    diagnosis = analyzer.run_analysis(analyzer.GroqProvider(), req)
    assert diagnosis["status"] == "AVAILABLE"
    assert diagnosis["recommendedAction"]["actionId"] == "RESUME_WORKER_CONSUMER"
    call.assert_called_once()


@pytest.mark.parametrize(("mode", "groq_key", "anthropic_key", "provider_type"), [
    ("auto", "", "unset", type(None)),
    ("auto", "", "anthropic-test-key", analyzer.AnthropicProvider),
    ("auto", "groq-test-key", "", analyzer.GroqProvider),
    ("auto", "groq-test-key", "anthropic-test-key", analyzer.GroqProvider),
    ("rules", "groq-test-key", "anthropic-test-key", type(None)),
    ("anthropic", "groq-test-key", "anthropic-test-key", analyzer.AnthropicProvider),
    ("groq", "groq-test-key", "anthropic-test-key", analyzer.GroqProvider),
    ("groq", "", "anthropic-test-key", type(None)),
    ("anthropic", "groq-test-key", "unset", type(None)),
])
def test_provider_selection_from_runtime_environment(monkeypatch, mode, groq_key, anthropic_key, provider_type):
    monkeypatch.setenv("ANALYSIS_PROVIDER", mode)
    monkeypatch.setenv("GROQ_API_KEY", groq_key)
    monkeypatch.setenv("ANTHROPIC_API_KEY", anthropic_key)
    assert isinstance(analyzer.configured_llm(), provider_type)
