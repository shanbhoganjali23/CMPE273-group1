import json
import logging
import pathlib
import uuid
from typing import Literal

from fastapi import Header, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from agentmesh_common import idempotency, rabbit
from agentmesh_common.app import create_app
from agentmesh_common.config import Settings, env, env_float
from agentmesh_common.errors import ApiError
from agentmesh_common.http import ServiceClient

from . import oauth
from . import users as users_mod
from .catalog import CATALOG
from .core import Ctx, Poller, action_view, incident_view
from .detector import Detector
from .pipeline import Pipeline
from .recovery import Recovery

log = logging.getLogger("agentmesh.control.auth")
settings = Settings("control-service")
settings.analysis_timeout = env_float("ANALYSIS_TIMEOUT_SECONDS", 60.0)
if env("AGENTMESH_REQUIRE_SECRETS", "false").lower() == "true" and (
        env("AGENTMESH_SESSION_SECRET", "dev-session-secret") == "dev-session-secret" or "operator123" in env("AGENTMESH_USERS", "")):
    raise RuntimeError("AGENTMESH_SESSION_SECRET and AGENTMESH_USERS must be configured when AGENTMESH_REQUIRE_SECRETS=true")
USERS = users_mod.Users(env("AGENTMESH_USERS", "operator:operator123:approver,viewer:viewer123:viewer"),
                        env("AGENTMESH_SESSION_SECRET", "dev-session-secret"), settings.api_token)
# Password login stays available for local development, tests and the evaluation script; switch it off in shared
# environments once Google sign-in is configured (AGENTMESH_PASSWORD_LOGIN=false).
PASSWORD_LOGIN = env("AGENTMESH_PASSWORD_LOGIN", "true").lower() != "false"
GOOGLE = oauth.GoogleSignIn(
    oauth.GoogleConfig(env("AGENTMESH_GOOGLE_CLIENT_ID", "").strip(), env("AGENTMESH_GOOGLE_CLIENT_SECRET", "").strip(),
                       env("AGENTMESH_OAUTH_REDIRECT_URL", "http://localhost:8080/api/auth/google/callback").strip()),
    oauth.EmailPolicy(oauth._csv(env("AGENTMESH_ALLOWED_EMAIL_DOMAINS", "sjsu.edu")),
                      oauth._csv(env("AGENTMESH_APPROVER_EMAILS", ""))),
    env("AGENTMESH_SESSION_SECRET", "dev-session-secret"))


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Strict):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class ActionRequest(Strict):
    actionId: str
    targetOrderId: str
    expectedIncidentVersion: int = Field(ge=0)


class Approval(Strict):
    decision: str = Field(pattern="^(APPROVE|REJECT)$")
    expectedVersion: int = Field(ge=0)


class PaymentFaultReq(Strict):
    mode: str = Field(pattern="^(none|error|latency)$")
    ttlSeconds: int = Field(ge=1, le=300)
    latencyMs: int | None = Field(default=None, ge=0, le=5000)


class WorkerFaultReq(Strict):
    mode: str = Field(pattern="^(none|pause)$")
    ttlSeconds: int = Field(ge=1, le=300)


class ProviderFaultReq(Strict):
    mode: str = Field(pattern="^(none|invalid|timeout|unavailable)$")
    count: int = Field(default=1, ge=1, le=20)


class AnalysisMode(Strict):
    mode: Literal["rules", "llm"]


def start(app):
    ctx = Ctx(app.state.db, app.state.client, app.state.settings, Poller(app.state.settings.api_token))
    ctx.pipeline = Pipeline(ctx)
    ctx.recovery = Recovery(ctx, env_float("VERIFY_TIMEOUT_SECONDS", 60.0))
    ctx.detector = Detector(ctx, ctx.pipeline)
    app.state.ctx = ctx
    ctx.detector.start()
    ctx.recovery.resume_incomplete()


def stop(app):
    app.state.ctx.detector.stop()


app = create_app("control-service", migrations_dir=pathlib.Path(__file__).parent.parent / "migrations", lock_key=7105,
                 db_url_env="CONTROL_DATABASE_URL", on_start=start, on_stop=stop, auth=USERS.authenticate,
                 open_paths=("/auth/login", "/auth/config", "/auth/google/"), settings=settings)


def ctx(request: Request) -> Ctx:
    return request.app.state.ctx


def new_key() -> str:
    return f"control-{uuid.uuid4()}"


# ---------------------------------------------------------------- auth
@app.get("/auth/config")
def auth_config():
    """Which sign-in methods the login page should offer."""
    return {"password": PASSWORD_LOGIN, "google": GOOGLE.config.enabled, "allowedDomains": GOOGLE.policy.allowed_domains}


@app.post("/auth/login")
def login(body: Login):
    if not PASSWORD_LOGIN:
        raise ApiError.forbidden("Password sign-in is disabled. Use Sign in with Google.")
    return USERS.login(body.username, body.password)


def _login_redirect(fragment: str = "", error: str = "") -> RedirectResponse:
    # Relative URL: the browser resolves it against the public host it is on (localhost or the Azure domain).
    resp = RedirectResponse(f"/login?error={error}" if error else f"/login#{fragment}", status_code=302)
    resp.delete_cookie(oauth.GoogleSignIn.COOKIE, path=GOOGLE.config.cookie_path)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/auth/google/start")
def google_start():
    try:
        url, cookie = GOOGLE.start()
    except oauth.SignInError as ex:
        return _login_redirect(error=ex.code)
    resp = RedirectResponse(url, status_code=302)
    resp.set_cookie(oauth.GoogleSignIn.COOKIE, cookie, max_age=oauth.STATE_TTL, path=GOOGLE.config.cookie_path,
                    httponly=True, samesite="lax", secure=GOOGLE.config.secure_cookie)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/auth/google/callback")
def google_callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
    if error:  # e.g. the user pressed Cancel at Google (access_denied)
        return _login_redirect(error="access_denied" if error == "access_denied" else "google_error")
    try:
        email, role, _name = GOOGLE.finish(code, state, request.cookies.get(oauth.GoogleSignIn.COOKIE))
    except oauth.SignInError as ex:
        log.warning("Google sign-in refused: %s (%s)", ex.code, ex)
        return _login_redirect(error=ex.code)
    session = USERS.issue(email, role)
    log.info("Google sign-in: %s as %s", email, role)
    return _login_redirect(fragment=f"token={session['token']}")


@app.get("/auth/me")
def me(request: Request):
    return request.state.principal


# ---------------------------------------------------------------- contract: incidents and actions
@app.get("/incidents")
def list_incidents(request: Request, limit: int = 30, status: str | None = None):
    rows = ctx(request).db.all("SELECT * FROM incidents WHERE (%s::text IS NULL OR status=%s) ORDER BY created_at DESC LIMIT %s",
                               (status, status, max(1, min(limit, 100))))
    return [incident_view(ctx(request).db, r) for r in rows]


@app.get("/incidents/{incidentId}")
def get_incident(incidentId: str, request: Request):
    try:
        uuid.UUID(incidentId)
    except ValueError:
        raise ApiError.bad_request("incidentId must be a UUID")
    row = ctx(request).db.one("SELECT * FROM incidents WHERE incident_id=%s", (incidentId,))
    if row is None:
        raise ApiError.not_found("Incident not found.")
    return incident_view(ctx(request).db, row)


@app.post("/incidents/{incidentId}/actions", status_code=201)
def create_action(incidentId: str, body: ActionRequest, request: Request, idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    users_mod.require_approver(request)
    c = ctx(request)
    key = idempotency.require_key(idempotency_key)
    phash = idempotency.payload_hash({"incidentId": incidentId, **body.model_dump()})
    with c.db.tx() as cur:
        idempotency.lock(cur, f"action:{incidentId}", key)
        found = idempotency.lookup(cur, f"action:{incidentId}", key, phash)
    if found:
        return found[1]
    action = c.recovery.propose(incidentId, body.actionId, body.targetOrderId, request.state.principal["name"], body.expectedIncidentVersion)
    with c.db.tx() as cur:
        idempotency.store(cur, f"action:{incidentId}", key, phash, 201, action)
    return action


@app.post("/actions/{recoveryActionId}/approval")
def approve(recoveryActionId: str, body: Approval, request: Request, idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    principal = users_mod.require_approver(request)
    return ctx(request).recovery.decide(recoveryActionId, body.decision, body.expectedVersion, principal, idempotency_key)


@app.get("/actions/{recoveryActionId}")
def get_action(recoveryActionId: str, request: Request):
    return ctx(request).recovery.get(recoveryActionId)


# ---------------------------------------------------------------- extensions (docs/contract-extensions.md)
@app.get("/settings/analysis")
def get_analysis_mode(request: Request):
    users_mod.require_approver(request)
    c = ctx(request)
    return c.client.get(c.s.analysis_url, "/internal/analysis-mode", op="analysis.mode.get", peer="analysis-service")


@app.put("/settings/analysis")
def set_analysis_mode(body: AnalysisMode, request: Request):
    users_mod.require_approver(request)
    c = ctx(request)
    return c.client.put(c.s.analysis_url, "/internal/analysis-mode", op="analysis.mode.set", peer="analysis-service",
                        json=body.model_dump())


@app.post("/incidents/{incidentId}/analysis")
def reanalyze(incidentId: str, request: Request):
    users_mod.require_approver(request)
    c = ctx(request)
    c.pipeline.reanalyze(incidentId)
    return get_incident(incidentId, request)


@app.get("/incidents/{incidentId}/recovery-blocker")
def recovery_blocker(incidentId: uuid.UUID, request: Request):
    return {"blocker": ctx(request).recovery.worker_blocker(str(incidentId))}


@app.get("/platform/overview")
def overview(request: Request):
    return ctx(request).snapshot or {"generatedAt": None, "services": [], "queues": None}


@app.get("/platform/catalog")
def catalog():
    return {"actions": [{"actionId": k, **v} for k, v in CATALOG.items()]}


@app.get("/simulations")
def simulations(request: Request):
    c = ctx(request)
    out = {}
    for name, base in (("payment", c.s.payment_url), ("worker", c.s.worker_url)):
        try:
            out[name] = c.poller.get(base + "/internal/faults")
        except Exception:
            out[name] = None
    return out


@app.post("/simulations/payment-fault")
def sim_payment(body: PaymentFaultReq, request: Request):
    users_mod.require_approver(request)
    c = ctx(request)
    if (body.mode == "latency") != (body.latencyMs is not None):
        raise ApiError.bad_request("latencyMs is required for (and only for) latency mode")
    return c.client.put(c.s.payment_url, "/internal/faults", op="simulation.payment_fault", peer="payment-service", key=new_key(),
                        json=body.model_dump(exclude_none=True))


@app.post("/simulations/worker-pause")
def sim_worker(body: WorkerFaultReq, request: Request):
    users_mod.require_approver(request)
    c = ctx(request)
    return c.client.put(c.s.worker_url, "/internal/faults", op="simulation.worker_pause", peer="worker-service", key=new_key(), json=body.model_dump())


@app.post("/simulations/ai-provider-fault")
def sim_ai(body: ProviderFaultReq, request: Request):
    users_mod.require_approver(request)
    c = ctx(request)
    return c.client.put(c.s.analysis_url, "/internal/provider-fault", op="simulation.ai_fault", peer="analysis-service", json=body.model_dump())


@app.post("/admin/reset")
def admin_reset(request: Request):
    """Demo reset: clears business data, spans, queues, incidents and faults in every service."""
    users_mod.require_approver(request)
    c = ctx(request)
    results = {}
    for name, base in (("worker", c.s.worker_url), ("order", c.s.order_url), ("inventory", c.s.inventory_url),
                       ("payment", c.s.payment_url), ("analysis", c.s.analysis_url)):
        try:
            c.client.post(base, "/internal/admin/reset", op=f"admin.reset.{name}", peer=name)
            results[name] = "RESET"
        except ApiError as err:
            results[name] = f"FAILED {err.code}"
    with c.db.tx() as cur:
        for t in ("action_audit", "recovery_actions", "incident_timeline", "incidents", "idempotency"):
            cur.execute(f"DELETE FROM {t}")
    results["control"] = "RESET"
    c.detector.backlog_since = None
    return results


# ---------------------------------------------------------------- dashboard gateway routes (session-authenticated)
# The browser only talks to this service; internal services stay private and never see browser credentials.
from fastapi.responses import JSONResponse  # noqa: E402


class OrderReq(Strict):
    itemId: str = Field(min_length=1, max_length=2048)
    quantity: int = Field(ge=1, le=100)


def _get(request: Request, base: str, path: str, params: dict | None = None):
    r = ctx(request).poller.http.get(base + path, params=params)
    return JSONResponse(r.json() if r.content else {}, status_code=r.status_code)


@app.post("/orders", status_code=202)
def place_order(body: OrderReq, request: Request, idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    c = ctx(request)
    return c.client.post(c.s.order_url, "/orders", op="order.create", peer="order-service",
                         key=idempotency.require_key(idempotency_key), json=body.model_dump())


@app.get("/orders")
def orders(request: Request, limit: int = 50, status: str | None = None):
    return _get(request, ctx(request).s.order_url, "/orders", {"limit": limit, **({"status": status} if status else {})})


@app.get("/orders/{orderId}")
def order(orderId: str, request: Request):
    return _get(request, ctx(request).s.order_url, f"/orders/{orderId}")


@app.get("/orders/{orderId}/history")
def order_history(orderId: str, request: Request):
    return _get(request, ctx(request).s.order_url, f"/orders/{orderId}/history")


@app.get("/traces")
def traces(request: Request, limit: int = 30, orderId: str | None = None):
    return _get(request, ctx(request).s.analysis_url, "/traces", {"limit": limit, **({"orderId": orderId} if orderId else {})})


@app.get("/traces/{traceId}/graph")
def trace_graph(traceId: str, request: Request):
    return _get(request, ctx(request).s.analysis_url, f"/traces/{traceId}/graph")


@app.get("/platform/stock")
def stock(request: Request):
    return _get(request, ctx(request).s.inventory_url, "/internal/stock")
