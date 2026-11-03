"""Bearer-token authentication. Service-to-service calls use one shared secret from the environment."""
import hashlib
import hmac

from .errors import ApiError


def constant_eq(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def bearer(request) -> str | None:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return None


def service_auth(token: str):
    def check(request):
        presented = bearer(request)
        if not presented or not constant_eq(token, presented):
            raise ApiError.unauthenticated()
        return {"name": "service", "role": "service"}
    return check


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()
