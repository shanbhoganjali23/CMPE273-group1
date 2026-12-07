"""Google sign-in (OpenID Connect authorization-code flow) and the email policy that decides who may sign in.

Google only proves who the user is. AgentMesh then issues its own session token, exactly like password login, so
roles, approvals and every API check stay unchanged.

Flow: browser -> GET /auth/google/start -> Google consent -> GET /auth/google/callback?code&state
      -> code exchanged with Google (server side, client secret never reaches the browser)
      -> ID token claims checked (issuer, audience, expiry, nonce) -> EmailPolicy -> session token
      -> redirect to /login#token=... (fragment, so the token is never sent to a server or written to access logs)
"""
import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urlparse

import httpx

from agentmesh_common.auth import constant_eq

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
STATE_TTL = 600  # seconds the user has to finish signing in at Google
CONSUMER_DOMAINS = {"gmail.com", "googlemail.com"}

_LOCAL_RE = re.compile(r"^[a-z0-9!#$%&'*+/=?^_`{|}~-]+(\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*$")
_DOMAIN_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


class SignInError(Exception):
    """Sign-in refused. `code` is a stable reason the login page turns into a message."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code


def _csv(value: str) -> list[str]:
    return [v.strip().lower() for v in (value or "").split(",") if v.strip()]


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# ---------------------------------------------------------------- email validator
class EmailPolicy:
    """Validates the email Google returned and maps it to a role.

    allowed_domains: e.g. ["sjsu.edu"]; "*" allows any domain (still requires a verified, well-formed address).
    approver_emails: exact addresses that get the approver role; everyone else allowed gets viewer.
    """

    def __init__(self, allowed_domains: list[str], approver_emails: list[str]):
        self.allowed_domains = [d.lstrip("@") for d in allowed_domains]
        self.approvers = set(approver_emails)

    @staticmethod
    def normalize(email) -> str:
        if not isinstance(email, str):
            raise SignInError("invalid_email", "email missing")
        return email.strip().lower()

    @staticmethod
    def check_syntax(email: str) -> tuple[str, str]:
        if len(email) > 254 or email.count("@") != 1:
            raise SignInError("invalid_email", "malformed address")
        local, domain = email.split("@")
        if not (1 <= len(local) <= 64) or not _LOCAL_RE.match(local) or not _DOMAIN_RE.match(domain):
            raise SignInError("invalid_email", "malformed address")
        return local, domain

    def evaluate(self, claims: dict) -> tuple[str, str]:
        """Return (email, role) or raise SignInError."""
        email = self.normalize(claims.get("email"))
        _, domain = self.check_syntax(email)
        if claims.get("email_verified") not in (True, "true"):
            raise SignInError("email_not_verified")
        if "*" not in self.allowed_domains and domain not in self.allowed_domains:
            raise SignInError("domain_not_allowed", domain)
        # Organisation accounts (e.g. SJSU Google Workspace) carry the hosted-domain claim `hd`. Requiring it stops a
        # personal Google account that merely registered an @sjsu.edu address from passing as an SJSU account.
        if domain not in CONSUMER_DOMAINS and str(claims.get("hd", "")).lower() != domain:
            raise SignInError("not_organization_account", domain)
        return email, ("approver" if email in self.approvers else "viewer")


# ---------------------------------------------------------------- OIDC client
@dataclass
class GoogleConfig:
    client_id: str
    client_secret: str
    redirect_url: str

    @property
    def enabled(self) -> bool:
        return bool(self.client_id and self.client_secret and self.redirect_url)

    @property
    def cookie_path(self) -> str:
        # The browser reaches control through the web proxy (/api/...), so scope the cookie to the browser-visible path.
        return urlparse(self.redirect_url).path.rsplit("/", 1)[0] or "/"

    @property
    def secure_cookie(self) -> bool:
        return urlparse(self.redirect_url).scheme == "https"


class GoogleSignIn:
    COOKIE = "agentmesh_oauth"

    def __init__(self, config: GoogleConfig, policy: EmailPolicy, secret: str, http_post=None):
        self.config, self.policy = config, policy
        self.secret = hashlib.sha256(b"agentmesh-oauth-state:" + secret.encode()).digest()
        self._post = http_post or (lambda url, data: httpx.post(url, data=data, timeout=10.0))

    # -- signed, short-lived state cookie (CSRF protection + nonce binding)
    def _sign(self, payload: dict) -> str:
        body = _b64e(json.dumps(payload, separators=(",", ":")).encode())
        sig = _b64e(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())
        return f"{body}.{sig}"

    def _unsign(self, value: str | None) -> dict:
        try:
            body, sig = (value or "").rsplit(".", 1)
            good = _b64e(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())
            if not constant_eq(good, sig):
                raise ValueError
            data = json.loads(_b64d(body))
            if data["exp"] < time.time():
                raise ValueError
            return data
        except Exception:
            raise SignInError("state_mismatch", "sign-in session missing, expired or tampered")

    def start(self) -> tuple[str, str]:
        """Return (Google authorization URL, value for the state cookie)."""
        if not self.config.enabled:
            raise SignInError("not_configured")
        state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        params = {"client_id": self.config.client_id, "redirect_uri": self.config.redirect_url, "response_type": "code",
                  "scope": "openid email profile", "state": state, "nonce": nonce, "prompt": "select_account"}
        domains = [d for d in self.policy.allowed_domains if d != "*"]
        if len(domains) == 1 and domains[0] not in CONSUMER_DOMAINS:
            params["hd"] = domains[0]  # hint only: Google pre-selects SJSU accounts; enforcement is EmailPolicy
        cookie = self._sign({"state": state, "nonce": nonce, "exp": int(time.time()) + STATE_TTL})
        return f"{GOOGLE_AUTH_URL}?{urlencode(params)}", cookie

    def finish(self, code: str | None, state: str | None, cookie: str | None) -> tuple[str, str, str]:
        """Validate the callback and return (email, role, display name)."""
        if not self.config.enabled:
            raise SignInError("not_configured")
        saved = self._unsign(cookie)
        if not state or not constant_eq(saved["state"], state):
            raise SignInError("state_mismatch", "state does not match")
        if not code:
            raise SignInError("google_error", "missing authorization code")
        claims = self._claims(self._exchange(code), saved["nonce"])
        email, role = self.policy.evaluate(claims)
        name = claims.get("name") if isinstance(claims.get("name"), str) else ""
        return email, role, name[:128]

    def _exchange(self, code: str) -> str:
        try:
            r = self._post(GOOGLE_TOKEN_URL, {"code": code, "client_id": self.config.client_id,
                                              "client_secret": self.config.client_secret,
                                              "redirect_uri": self.config.redirect_url, "grant_type": "authorization_code"})
        except httpx.HTTPError as ex:
            raise SignInError("google_error", f"token endpoint unreachable: {type(ex).__name__}")
        if r.status_code != 200:
            raise SignInError("google_error", f"token endpoint returned {r.status_code}")
        token = (r.json() or {}).get("id_token")
        if not isinstance(token, str):
            raise SignInError("google_error", "no id_token in response")
        return token

    def _claims(self, id_token: str, nonce: str) -> dict:
        # The ID token comes straight from Google's token endpoint over TLS, authenticated with our client secret, so
        # OIDC Core 3.1.3.7 allows TLS server validation in place of checking the token signature. The claims below are
        # still checked.
        try:
            claims = json.loads(_b64d(id_token.split(".")[1]))
        except Exception:
            raise SignInError("google_error", "unreadable id_token")
        if claims.get("iss") not in GOOGLE_ISSUERS:
            raise SignInError("google_error", "unexpected issuer")
        aud = claims.get("aud")
        if aud != self.config.client_id and not (isinstance(aud, list) and self.config.client_id in aud):
            raise SignInError("google_error", "token issued for another client")
        if not isinstance(claims.get("exp"), (int, float)) or claims["exp"] < time.time() - 60:
            raise SignInError("google_error", "token expired")
        if not isinstance(claims.get("nonce"), str) or not constant_eq(claims["nonce"], nonce):
            raise SignInError("state_mismatch", "nonce mismatch")
        return claims
