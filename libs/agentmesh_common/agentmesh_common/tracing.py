"""OpenTelemetry tracing with W3C Trace Context.

Spans are exported to the analysis service (which reconstructs the dependency graph) and, optionally,
to any OTLP endpoint (e.g. Jaeger) when OTEL_EXPORTER_OTLP_ENDPOINT is set.
The same propagator is used for HTTP headers and for message payload `context` objects, so the trace
continues across the RabbitMQ boundary.
"""
import logging
import re
from contextlib import contextmanager

import httpx
from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.trace import SpanKind, Status, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from .timeutil import iso
from datetime import datetime, timezone

log = logging.getLogger("agentmesh.tracing")
TRACEPARENT_RE = re.compile(r"^00-(?!0{32}-)[0-9a-f]{32}-(?!0{16}-)[0-9a-f]{16}-[0-9a-f]{2}$")
_propagator = TraceContextTextMapPropagator()
_provider: TracerProvider | None = None
_tracer = None
_service = "unknown"

KIND_NAMES = {SpanKind.SERVER: "SERVER", SpanKind.CLIENT: "CLIENT", SpanKind.PRODUCER: "PRODUCER",
              SpanKind.CONSUMER: "CONSUMER", SpanKind.INTERNAL: "INTERNAL"}


def _ts(ns: int) -> str:
    return iso(datetime.fromtimestamp(ns / 1e9, tz=timezone.utc))


class AnalysisExporter(SpanExporter):
    """Posts finished spans to the analysis service's span store."""

    def __init__(self, base_url: str, token: str):
        self.url = base_url.rstrip("/") + "/internal/spans"
        self.http = httpx.Client(timeout=httpx.Timeout(3.0, connect=1.0), headers={"Authorization": f"Bearer {token}"})

    def export(self, spans) -> SpanExportResult:
        payload = []
        for s in spans:
            ctx = s.get_span_context()
            attrs = {k: v for k, v in (s.attributes or {}).items() if isinstance(v, (str, int, float, bool))}
            payload.append({
                "traceId": format(ctx.trace_id, "032x"), "spanId": format(ctx.span_id, "016x"),
                "parentSpanId": format(s.parent.span_id, "016x") if s.parent else None,
                "service": (s.resource.attributes.get("service.name") or _service),
                "operation": s.name[:512], "kind": KIND_NAMES.get(s.kind, "INTERNAL"),
                "status": "ERROR" if s.status.status_code == StatusCode.ERROR else "OK",
                "eventId": attrs.get("agentmesh.event_id"), "orderId": attrs.get("agentmesh.order_id"),
                "contextPreserved": attrs.get("agentmesh.context_preserved"),
                "remoteTraceId": attrs.get("agentmesh.remote_trace_id"),
                "startedAt": _ts(s.start_time), "finishedAt": _ts(s.end_time), "attributes": attrs})
        try:
            r = self.http.post(self.url, json={"spans": payload})
            return SpanExportResult.SUCCESS if r.status_code < 300 else SpanExportResult.FAILURE
        except Exception as ex:
            log.warning("span export failed: %s", type(ex).__name__)
            return SpanExportResult.FAILURE

    def shutdown(self):
        self.http.close()


def init_tracing(service: str, analysis_url: str | None, token: str, otlp_endpoint: str = "", schedule_ms: int = 400):
    global _provider, _tracer, _service
    _service = service
    _provider = TracerProvider(resource=Resource.create({"service.name": service}))
    if analysis_url:
        _provider.add_span_processor(BatchSpanProcessor(AnalysisExporter(analysis_url, token),
                                                        schedule_delay_millis=schedule_ms))
    if otlp_endpoint:
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            _provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=otlp_endpoint.rstrip("/") + "/v1/traces")))
        except ImportError:
            log.warning("OTLP exporter package not installed; skipping OTLP export")
    _tracer = _provider.get_tracer("agentmesh")
    return _provider


def flush(timeout_ms: int = 5000):
    if _provider:
        _provider.force_flush(timeout_ms)


def tracer():
    global _tracer, _provider
    if _tracer is None:  # tracing not initialised (e.g. unit tests): spans are created but never exported
        _provider = TracerProvider()
        _tracer = _provider.get_tracer("agentmesh")
    return _tracer


def valid_traceparent(value) -> bool:
    return isinstance(value, str) and bool(TRACEPARENT_RE.match(value))


def extract(carrier: dict | None):
    """Return an OTel context extracted from a carrier (HTTP headers or message `context`), or None."""
    if not carrier or not valid_traceparent(carrier.get("traceparent")):
        return None
    clean = {"traceparent": carrier["traceparent"]}
    ts = carrier.get("tracestate")
    if isinstance(ts, str) and 0 < len(ts) <= 512:
        clean["tracestate"] = ts
    return _propagator.extract(clean, context=otel_context.Context())


def inject() -> dict:
    """Serialise the current span context into a traceparent/tracestate carrier."""
    carrier: dict = {}
    _propagator.inject(carrier)
    return carrier


def current_trace_id() -> str | None:
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else None


def current_span_id() -> str | None:
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.span_id, "016x") if ctx.is_valid else None


def set_attrs(**attrs):
    span = trace.get_current_span()
    for k, v in attrs.items():
        if v is not None:
            span.set_attribute(k.replace("__", "."), v)


@contextmanager
def start_span(name: str, kind=SpanKind.INTERNAL, parent=None, attributes: dict | None = None):
    """Start a span as current. `parent` is an OTel Context (e.g. extracted from a message) or None."""
    with tracer().start_as_current_span(name, context=parent, kind=kind, attributes=attributes or {},
                                        record_exception=False, set_status_on_exception=False) as span:
        try:
            yield span
        except Exception as ex:
            code = getattr(ex, "code", None) or type(ex).__name__
            span.set_attribute("error.code", str(code))
            span.set_status(Status(StatusCode.ERROR, str(ex)[:200]))
            raise


def mark_error(code: str, message: str = ""):
    span = trace.get_current_span()
    span.set_attribute("error.code", code)
    span.set_status(Status(StatusCode.ERROR, message[:200]))
