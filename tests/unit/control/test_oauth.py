"""Google sign-in: email validator, state/nonce protection and ID-token claim checks (no network)."""
import base64
import json
import time
from urllib.parse import parse_qs, urlparse

import pytest

from app import oauth, users

CLIENT = "client-123.apps.googleusercontent.com"
REDIRECT = "http://localhost:8080/api/auth/google/callback"


def policy(approvers=("lead@sjsu.edu",), domains=("sjsu.edu",)):
    return oauth.EmailPolicy(list(domains), list(approvers))


def claims(**over):
    base = {"email": "student@sjsu.edu", "email_verified": True, "hd": "sjsu.edu"}
    base.update(over)
    return base


# ---------------------------------------------------------------- email validator
def test_sjsu_account_is_viewer_and_listed_email_is_approver():
    p = policy()
    assert p.evaluate(claims()) == ("student@sjsu.edu", "viewer")
    assert p.evaluate(claims(email="Lead@SJSU.edu ")) == ("lead@sjsu.edu", "approver")


@pytest.mark.parametrize("over,code", [
    ({"email": "someone@gmail.com", "hd": None}, "domain_not_allowed"),
    ({"email": "x@notsjsu.edu", "hd": "notsjsu.edu"}, "domain_not_allowed"),
    ({"email": "x@sjsu.edu.evil.com", "hd": "sjsu.edu.evil.com"}, "domain_not_allowed"),
    ({"email_verified": False}, "email_not_verified"),
    ({"email_verified": None}, "email_not_verified"),
    ({"hd": None}, "not_organization_account"),
    ({"hd": "other.edu"}, "not_organization_account"),
    ({"email": "no-at-sign"}, "invalid_email"),
    ({"email": "a@b@sjsu.edu"}, "invalid_email"),
    ({"email": ".dot@sjsu.edu"}, "invalid_email"),
    ({"email": "two..dots@sjsu.edu"}, "invalid_email"),
    ({"email": "x" * 65 + "@sjsu.edu"}, "invalid_email"),
    ({"email": None}, "invalid_email"),
])
def test_rejections(over, code):
    with pytest.raises(oauth.SignInError) as ex:
        policy().evaluate(claims(**over))
    assert ex.value.code == code


def test_wildcard_and_consumer_domains_need_no_hosted_domain():
    p = policy(domains=("*",))
    assert p.evaluate(claims(email="someone@gmail.com", hd=None))[0] == "someone@gmail.com"
    with pytest.raises(oauth.SignInError):
        p.evaluate(claims(email="someone@gmail.com", hd=None, email_verified=False))


# ---------------------------------------------------------------- flow
def id_token(**over):
    body = {"iss": "https://accounts.google.com", "aud": CLIENT, "exp": int(time.time()) + 300, **claims(), **over}
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return f"{enc({'alg': 'RS256'})}.{enc(body)}.sig"


class FakeResp:
    def __init__(self, status, data):
        self.status_code, self._data = status, data

    def json(self):
        return self._data


def sign_in(token_factory=None, status=200, configured=True):
    seen = {}

    def post(url, data):
        seen.update(data)
        return FakeResp(status, {"id_token": token_factory(seen) if token_factory else None})

    cfg = oauth.GoogleConfig(CLIENT if configured else "", "secret", REDIRECT)
    return oauth.GoogleSignIn(cfg, policy(), "session-secret", http_post=post), seen


def start(g):
    url, cookie = g.start()
    q = parse_qs(urlparse(url).query)
    return q, cookie


def test_full_sign_in_returns_identity_and_sends_secret_server_side():
    nonce = {}
    g, seen = sign_in(lambda _: id_token(nonce=nonce["n"], name="Sam Student"))
    q, cookie = start(g)
    nonce["n"] = q["nonce"][0]
    assert q["hd"] == ["sjsu.edu"] and q["redirect_uri"] == [REDIRECT] and "openid" in q["scope"][0]
    assert "client_secret" not in q
    assert g.finish("auth-code", q["state"][0], cookie) == ("student@sjsu.edu", "viewer", "Sam Student")
    assert seen["code"] == "auth-code" and seen["client_secret"] == "secret"


def test_state_tampering_and_expiry_are_rejected(monkeypatch):
    g, _ = sign_in(lambda _: id_token())
    q, cookie = start(g)
    for st, ck in [("wrong", cookie), (q["state"][0], cookie[:-2] + "xx"), (q["state"][0], None)]:
        with pytest.raises(oauth.SignInError) as ex:
            g.finish("code", st, ck)
        assert ex.value.code == "state_mismatch"
    monkeypatch.setattr(oauth, "STATE_TTL", -1)
    q, cookie = start(g)
    with pytest.raises(oauth.SignInError) as ex:
        g.finish("code", q["state"][0], cookie)
    assert ex.value.code == "state_mismatch"


@pytest.mark.parametrize("over,code", [
    ({"aud": "someone-else"}, "google_error"),
    ({"iss": "https://evil.example"}, "google_error"),
    ({"exp": int(time.time()) - 3600}, "google_error"),
    ({"nonce": "replayed"}, "state_mismatch"),
    ({"email": "x@gmail.com", "hd": None}, "domain_not_allowed"),
])
def test_bad_id_token_claims(over, code):
    holder = {}
    g, _ = sign_in(lambda _: id_token(**{"nonce": holder["n"], **over}))
    q, cookie = start(g)
    holder["n"] = q["nonce"][0]
    with pytest.raises(oauth.SignInError) as ex:
        g.finish("code", q["state"][0], cookie)
    assert ex.value.code == code


def test_google_token_endpoint_failure_and_unconfigured():
    g, _ = sign_in(lambda _: id_token(), status=400)
    q, cookie = start(g)
    with pytest.raises(oauth.SignInError) as ex:
        g.finish("code", q["state"][0], cookie)
    assert ex.value.code == "google_error"
    g2, _ = sign_in(configured=False)
    with pytest.raises(oauth.SignInError) as ex:
        g2.start()
    assert ex.value.code == "not_configured"


def test_issued_session_works_with_existing_auth():
    u = users.Users("op:pw:approver", "secret", "svc")
    tok = u.issue("lead@sjsu.edu", "approver")["token"]

    class Req:
        headers = {"authorization": f"Bearer {tok}"}
    assert u.authenticate(Req) == {"name": "lead@sjsu.edu", "role": "approver"}
    with pytest.raises(ValueError):
        u.issue("x@sjsu.edu", "admin")
