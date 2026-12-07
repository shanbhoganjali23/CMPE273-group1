from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient

from app import analyzer, main
from test_analysis import CHAIN_EDGES, CHAIN_NODES, request


class ModeStore:
    def __init__(self):
        self.enabled = False

    def one(self, sql, params=None):
        if params is not None:
            self.enabled, = params
        return {"llm_enabled": self.enabled}

    def execute(self, sql):
        assert sql == main.READ_MODE

    def fetchone(self):
        return {"llm_enabled": self.enabled}


def test_analysis_switches_from_rules_to_llm_and_back(monkeypatch):
    calls = []

    def diagnose(req):
        calls.append(req.requestId)
        return analyzer.RulesProvider().diagnose(req)

    monkeypatch.setattr(analyzer, "configured_llm", lambda: SimpleNamespace(model_id="test-llm", diagnose=diagnose))
    monkeypatch.setattr(main.app.state, "db", ModeStore(), raising=False)
    monkeypatch.setattr(main.idempotency, "run", lambda db, op, key, payload, handler: handler(db))
    main.start(main.app)
    client = TestClient(main.app, headers={"Authorization": f"Bearer {main.settings.api_token}"})
    mode_path = "/internal/analysis-mode"

    def model_for_new_diagnosis():
        body = request(CHAIN_NODES, CHAIN_EDGES)
        response = client.post("/analysis", json=body.model_dump(), headers={"Idempotency-Key": str(uuid4())})
        assert response.status_code == 200
        return response.json()["modelId"]

    assert client.get(mode_path).json() == {"mode": "rules", "llmModelId": "test-llm"}
    assert model_for_new_diagnosis() == "agentmesh-rules-v1"
    assert calls == []
    assert client.put(mode_path, json={"mode": "llm"}).json()["mode"] == "llm"
    main.start(main.app)
    assert model_for_new_diagnosis() == "test-llm"
    assert len(calls) == 1
    assert client.put(mode_path, json={"mode": "rules"}).json()["mode"] == "rules"
    assert model_for_new_diagnosis() == "agentmesh-rules-v1"
    assert len(calls) == 1


def test_analysis_cannot_enable_llm_without_configuration(monkeypatch):
    monkeypatch.setattr(analyzer, "configured_llm", lambda: None)
    monkeypatch.setattr(main.app.state, "db", ModeStore(), raising=False)
    main.start(main.app)
    client = TestClient(main.app, headers={"Authorization": f"Bearer {main.settings.api_token}"})
    response = client.put("/internal/analysis-mode", json={"mode": "llm"})
    assert response.status_code == 409
    assert response.json()["code"] == "LLM_NOT_CONFIGURED"
    assert client.get("/internal/analysis-mode").json() == {"mode": "rules", "llmModelId": None}
