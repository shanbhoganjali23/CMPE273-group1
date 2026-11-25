import time

import pytest

from app import users
from app.catalog import ALLOWED_BY_KIND, CATALOG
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
