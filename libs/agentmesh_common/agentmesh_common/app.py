"""FastAPI application factory: auth, tracing, metrics, error contract, health and log endpoints."""
import logging
import pathlib
import time
import uuid
from contextlib import asynccontextmanager, nullcontext

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from opentelemetry.trace import SpanKind
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware

from . import logs, tracing
from .auth import service_auth
from .config import Settings
from .db import IDEMPOTENCY_DDL, Database
from .errors import ApiError
from .http import ServiceClient

log = logging.getLogger("agentmesh.app")
REQS = Counter("agentmesh_http_requests_total", "HTTP requests", ["service", "method", "route", "status"])
LAT = Histogram("agentmesh_http_request_seconds", "HTTP latency", ["service", "route"])
OPEN_PATHS = ("/health/", "/metrics")


class CoreMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, service: str, auth, open_paths: tuple = ()):
        super().__init__(app)
        self.service, self.auth, self.open_paths = service, auth, tuple(OPEN_PATHS) + tuple(open_paths)

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if path.startswith(self.open_paths):
            return await call_next(request)
        corr = str(uuid.uuid4())
        try:
            request.state.principal = self.auth(request)
        except ApiError as err:
            return JSONResponse(err.body(corr), status_code=err.status)
        parent = tracing.extract({"traceparent": request.headers.get("traceparent"),
                                  "tracestate": request.headers.get("tracestate")})
        started = time.perf_counter()
        status = 500
        # UI/operator polling (GET without an incoming trace context) is not traced to keep the span store meaningful
        quiet = request.method == "GET" and parent is None
        cm = nullcontext() if quiet else tracing.start_span(
            f"{request.method} {path}", SpanKind.SERVER, parent=parent,
            attributes={"http.method": request.method, "agentmesh.context_preserved": parent is not None})
        with cm as span:
            try:
                response = await call_next(request)
                status = response.status_code
            except Exception:
                log.exception("unhandled error")
                request.state.error_code = "INTERNAL"
                response = JSONResponse(ApiError(500, "INTERNAL", "Internal error.", True).body(corr), status_code=500)
                status = 500
            route = request.scope.get("route")
            template = getattr(route, "path", path)
            code = getattr(request.state, "error_code", None)
            if span is not None:
                span.update_name(f"{request.method} {template}")
                span.set_attribute("http.route", template)
                span.set_attribute("http.status_code", status)
                if status >= 400:
                    span.set_attribute("error.code", code or f"HTTP_{status}")
                if status >= 500:
                    tracing.mark_error(code or f"HTTP_{status}")
        REQS.labels(self.service, request.method, template, str(status)).inc()
        LAT.labels(self.service, template).observe(time.perf_counter() - started)
        response.headers["X-Correlation-Id"] = corr
        return response


def create_app(service: str, *, migrations_dir: pathlib.Path | None = None, lock_key: int = 1, db_url_env: str | None = None,
               auth=None, ready_checks: dict | None = None, on_start=None, on_stop=None, title: str | None = None,
               settings: Settings | None = None, open_paths: tuple = ()) -> FastAPI:
    settings = settings or Settings(service)
    logs.setup_logging(service, settings.log_level)
    tracing.init_tracing(service, settings.analysis_url if settings.report_spans else None, settings.api_token,
                         settings.otlp_endpoint)
    checks = ready_checks or {}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = settings
        app.state.client = ServiceClient(settings)
        app.state.db = None
        if db_url_env:
            import os
            db = Database(os.environ[db_url_env])
            db.open()
            db.run(IDEMPOTENCY_DDL)
            if migrations_dir:
                db.migrate(migrations_dir, lock_key)
            app.state.db = db
        if on_start:
            on_start(app)
        log.info("%s started", service)
        yield
        if on_stop:
            on_stop(app)
        tracing.flush(2000)
        if app.state.db:
            app.state.db.close()

    app = FastAPI(title=title or f"AgentMesh {service}", lifespan=lifespan, docs_url="/docs", redoc_url=None)
    app.add_middleware(CoreMiddleware, service=service, auth=auth or service_auth(settings.api_token), open_paths=open_paths)

    @app.exception_handler(ApiError)
    async def api_error(request: Request, err: ApiError):
        request.state.error_code = err.code
        return JSONResponse(err.body(), status_code=err.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, err: RequestValidationError):
        request.state.error_code = "BAD_REQUEST"
        first = err.errors()[0] if err.errors() else {}
        where = ".".join(str(p) for p in first.get("loc", []) if p != "body")
        return JSONResponse(ApiError.bad_request(f"Invalid request: {where} {first.get('msg', '')}".strip()).body(), status_code=400)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, err: StarletteHTTPException):
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(err.status_code, "HTTP_ERROR")
        request.state.error_code = code
        return JSONResponse(ApiError(err.status_code, code, str(err.detail), False).body(), status_code=err.status_code)

    @app.get("/health/live")
    def live():
        return {"status": "UP"}

    @app.get("/health/ready")
    def ready():
        problems = []
        if app.state.db is not None and not app.state.db.ping():
            problems.append("database")
        for name, fn in checks.items():
            try:
                if not fn(app):
                    problems.append(name)
            except Exception:
                problems.append(name)
        if problems:
            return JSONResponse(ApiError.unavailable("Not ready: " + ", ".join(problems)).body(), status_code=503)
        return {"status": "UP"}

    @app.get("/metrics")
    def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/internal/logs")
    def recent(orderId: str | None = None, limit: int = 50):
        return {"service": service, "records": logs.recent_logs(orderId, min(limit, 200))}

    return app
