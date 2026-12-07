import time
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app import main, users
from app.catalog import ALLOWED_BY_KIND, CATALOG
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
