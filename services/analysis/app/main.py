import pathlib
import uuid

from fastapi import Header, Request

from agentmesh_common import idempotency
from agentmesh_common.app import create_app
from agentmesh_common.config import Settings
from agentmesh_common.errors import ApiError

from . import analyzer, graph
from .schemas import CATALOGUE, AnalysisMode, AnalysisRequest, ProviderFault, SpanBatch

settings = Settings("analysis-service")
settings.report_spans = False  # the analysis service is the span store; it does not report spans about itself


def start(app):
    app.state.provider_faults = analyzer.ProviderFaults()
    app.state.rules_provider = analyzer.ChaosProvider(analyzer.RulesProvider(), app.state.provider_faults)
    llm = analyzer.configured_llm()
    app.state.llm_provider = analyzer.ChaosProvider(llm, app.state.provider_faults) if llm else None


app = create_app("analysis-service", migrations_dir=pathlib.Path(__file__).parent.parent / "migrations", lock_key=7102,
                 db_url_env="ANALYSIS_DATABASE_URL", on_start=start, settings=settings)

READ_MODE = "SELECT llm_enabled FROM analysis_settings WHERE singleton"


def mode_status(request: Request, llm_enabled: bool):
    llm = request.app.state.llm_provider
    return {"mode": "llm" if llm_enabled and llm is not None else "rules",
            "llmModelId": llm.model_id if llm is not None else None}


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
    def diagnose(cur):
        cur.execute(READ_MODE)
        provider = request.app.state.rules_provider
        if cur.fetchone()["llm_enabled"] and request.app.state.llm_provider is not None:
            provider = request.app.state.llm_provider
        return 200, analyzer.run_analysis(provider, body)

    return idempotency.run(request.app.state.db, "analysis", idempotency_key, body.model_dump(), diagnose)[1]


# --- Extensions (docs/contract-extensions.md)
@app.get("/internal/analysis-mode")
def get_analysis_mode(request: Request):
    row = request.app.state.db.one(READ_MODE)
    return mode_status(request, row["llm_enabled"])


@app.put("/internal/analysis-mode")
def set_analysis_mode(body: AnalysisMode, request: Request):
    enabled = body.mode == "llm"
    if enabled and request.app.state.llm_provider is None:
        raise ApiError.conflict("Configure an LLM provider and API key before enabling AI diagnosis.", "LLM_NOT_CONFIGURED")
    row = request.app.state.db.one("UPDATE analysis_settings SET llm_enabled=%s WHERE singleton RETURNING llm_enabled", (enabled,))
    return mode_status(request, row["llm_enabled"])


@app.put("/internal/provider-fault")
def provider_fault(body: ProviderFault, request: Request):
    """Controlled AI-provider failure for the next N calls (exercises timeout/invalid-output handling)."""
    request.app.state.provider_faults.set(body.mode, body.count)
    return body.model_dump()


@app.post("/internal/admin/reset")
def reset(request: Request):
    graph.reset(request.app.state.db)
    request.app.state.provider_faults.set("none", 0)
    return {"status": "RESET"}
