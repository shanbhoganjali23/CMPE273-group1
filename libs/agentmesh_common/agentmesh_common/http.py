"""Outbound service-to-service HTTP client with trace propagation, idempotency keys and timeouts."""
import httpx
from opentelemetry.trace import SpanKind

from . import tracing
from .config import Settings
from .errors import ApiError


class ServiceClient:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.http = httpx.Client(
            timeout=httpx.Timeout(settings.http_read_timeout, connect=settings.http_connect_timeout),
            limits=httpx.Limits(max_connections=50, max_keepalive_connections=20))

    def request(self, method: str, base: str, path: str, *, op: str | None = None, peer: str = "", json=None,
                key: str | None = None, read_timeout: float | None = None, params=None, token: str | None = None):
        name = op or f"HTTP {method} {path.split('?')[0]}"
        with tracing.start_span(name, SpanKind.CLIENT, attributes={"http.method": method, "peer.service": peer}) as span:
            headers = {"Authorization": f"Bearer {token or self.settings.api_token}", **tracing.inject()}
            if key:
                headers["Idempotency-Key"] = key
            timeout = httpx.Timeout(read_timeout or self.settings.http_read_timeout, connect=self.settings.http_connect_timeout)
            try:
                resp = self.http.request(method, base.rstrip("/") + path, json=json, headers=headers,
                                         params=params, timeout=timeout)
            except (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout) as ex:
                raise ApiError.timeout(f"{peer or base} did not answer in time") from ex
            except httpx.TransportError as ex:
                raise ApiError.unavailable(f"{peer or base} is unreachable") from ex
            span.set_attribute("http.status_code", resp.status_code)
            if resp.status_code >= 400:
                try:
                    body = resp.json()
                except Exception:
                    body = {}
                err = ApiError(resp.status_code, str(body.get("code", "DOWNSTREAM_ERROR")),
                               str(body.get("message", f"{peer or base} returned {resp.status_code}")),
                               bool(body.get("retryable", resp.status_code >= 500)))
                raise err
            return resp.json() if resp.content else {}

    def get(self, base, path, **kw): return self.request("GET", base, path, **kw)
    def post(self, base, path, **kw): return self.request("POST", base, path, **kw)
    def put(self, base, path, **kw): return self.request("PUT", base, path, **kw)
