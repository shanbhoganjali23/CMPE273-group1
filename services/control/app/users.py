"""Operator authentication. Sessions are HMAC-signed tokens; the approver identity always comes from the token.
Identities come from password login (local/dev) or Google sign-in (see oauth.py); both end in Users.issue()."""
import base64
import hashlib
import hmac
import json
import time

from agentmesh_common.auth import bearer, constant_eq
from agentmesh_common.errors import ApiError

TTL = 8 * 3600


class Users:
    def __init__(self, spec: str, secret: str, service_token: str):
        self.users = {}
        for entry in filter(None, (e.strip() for e in spec.split(","))):
            name, password, role = entry.split(":")
            self.users[name] = (password, role)
        self.secret, self.service_token = secret.encode(), service_token

    def login(self, username: str, password: str) -> dict:
        rec = self.users.get(username)
        if not rec or not constant_eq(rec[0], password):
            raise ApiError.unauthenticated("Invalid username or password.")
        return self.issue(username, rec[1])

    def issue(self, name: str, role: str) -> dict:
        """Create a session token for an already-authenticated identity (password login or Google sign-in)."""
        if role not in ("approver", "viewer"):
            raise ValueError(f"unknown role {role}")
        payload = base64.urlsafe_b64encode(json.dumps({"sub": name, "role": role, "exp": int(time.time()) + TTL}).encode()).decode()
        sig = hmac.new(self.secret, payload.encode(), hashlib.sha256).hexdigest()
        return {"token": f"{payload}.{sig}", "user": {"name": name, "role": role}, "expiresIn": TTL}

    def authenticate(self, request):
        token = bearer(request)
        if not token:
            raise ApiError.unauthenticated()
        if constant_eq(self.service_token, token):
            return {"name": "service", "role": "service"}
        try:
            payload, sig = token.rsplit(".", 1)
            good = hmac.new(self.secret, payload.encode(), hashlib.sha256).hexdigest()
            if not constant_eq(good, sig):
                raise ValueError
            data = json.loads(base64.urlsafe_b64decode(payload.encode()))
            if data["exp"] < time.time():
                raise ValueError
            return {"name": data["sub"], "role": data["role"]}
        except Exception:
            raise ApiError.unauthenticated("Session is invalid or expired.")


def require_approver(request):
    p = request.state.principal
    if p["role"] != "approver":
        raise ApiError.forbidden("This operation requires the approver role.")
    return p
