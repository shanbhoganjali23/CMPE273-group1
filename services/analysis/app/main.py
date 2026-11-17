import pathlib
import uuid

from fastapi import Header, Request

from agentmesh_common import idempotency
from agentmesh_common.app import create_app
from agentmesh_common.config import Settings
from agentmesh_common.errors import ApiError

from . import analyzer, graph
from .schemas import CATALOGUE, AnalysisRequest, ProviderFault, SpanBatch

settings = Settings("analysis-service")
settings.report_spans = False  # the analysis service is the span store; it does not report spans about itself


def start(app):
    app.state.provider = analyzer.make_provider()


app = create_app("analysis-service", migrations_dir=pathlib.Path(__file__).parent.parent / "migrations", lock_key=7102,
                 db_url_env="ANALYSIS_DATABASE_URL", on_start=start, settings=settings)


@app.post("/internal/spans", status_code=202)
def ingest_spans(body: SpanBatch, request: Request):
    return {"accepted": graph.ingest(request.app.state.db, body.spans)}


@app.get("/traces")
def traces(request: Request, limit: int = 30, orderId: str | None = None):
    return graph.list_traces(request.app.state.db, limit, orderId)


@app.get("/traces/{traceId}/graph")
def trace_graph(traceId: str, request: Request):
    if len(traceId) != 32 or any(c not in "0123456789abcdef" for c in traceId) or set(traceId) == {"0"}:
        raise ApiError.bad_request("traceId must be 32 lowercase hex characters.")
    return graph.build_graph(request.app.state.db, traceId)


@app.post("/analysis")
def analysis(body: AnalysisRequest, request: Request, idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    for label, value in (("requestId", body.requestId), ("incidentId", body.incidentId), ("targetOrderId", body.targetOrderId)):
        try:
            uuid.UUID(value)
        except ValueError:
            raise ApiError.bad_request(f"{label} must be a UUID")
    if body.evidence.incidentId != body.incidentId or body.evidence.targetOrderId != body.targetOrderId:
        raise ApiError.unprocessable("Evidence does not belong to this incident/target.")
    ids = [r.id for r in body.evidence.records]
    if len(ids) != len(set(ids)):
        raise ApiError.unprocessable("Evidence record ids must be unique.")
    if body.graph.traceId not in body.traceIds:
        raise ApiError.unprocessable("graph.traceId must be one of traceIds.")
    if any(a not in CATALOGUE for a in body.allowedActionIds):
        raise ApiError.unprocessable("allowedActionIds contains an action outside the catalogue.")
    return idempotency.run(request.app.state.db, "analysis", idempotency_key, body.model_dump(),
                           lambda cur: (200, analyzer.run_analysis(request.app.state.provider, body)))[1]


# --- Extensions (docs/contract-extensions.md)
@app.put("/internal/provider-fault")
def provider_fault(body: ProviderFault, request: Request):
    """Controlled AI-provider failure for the next N calls (exercises timeout/invalid-output handling)."""
    request.app.state.provider.set(body.mode, body.count)
    return body.model_dump()


@app.post("/internal/admin/reset")
def reset(request: Request):
    graph.reset(request.app.state.db)
    request.app.state.provider.set("none", 0)
    return {"status": "RESET"}
