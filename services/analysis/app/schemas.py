"""Pydantic mirrors of contracts/common.schema.json, graph.schema.json and incident-evidence.schema.json."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

HEX32 = "^[0-9a-f]{32}$"
CATALOGUE = ("CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER", "RESUME_WORKER_CONSUMER")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SpanIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    traceId: str = Field(pattern=HEX32)
    spanId: str = Field(pattern="^[0-9a-f]{16}$")
    parentSpanId: str | None = Field(default=None, pattern="^[0-9a-f]{16}$")
    service: str = Field(min_length=1, max_length=256)
    operation: str = Field(min_length=1, max_length=512)
    kind: str
    status: str
    eventId: str | None = None
    orderId: str | None = None
    contextPreserved: bool | None = None
    remoteTraceId: str | None = None
    startedAt: str
    finishedAt: str
    attributes: dict = {}


class SpanBatch(Strict):
    spans: list[SpanIn] = Field(max_length=500)


class Node(Strict):
    id: str
    traceId: str
    spanId: str
    service: str
    operation: str
    kind: str | None = None
    status: str | None = None
    startedAt: str | None = None
    durationMs: int | None = None
    errorCode: str | None = None
    eventId: str | None = None


class Edge(Strict):
    id: str
    source: str
    target: str
    type: Literal["PARENT_CHILD", "SPAN_LINK", "MESSAGE_CORRELATION"]
    eventId: str | None = None


class Graph(Strict):
    traceId: str = Field(pattern=HEX32)
    completeness: Literal["COMPLETE", "PARTIAL"]
    gaps: list[str] = Field(max_length=100)
    nodes: list[Node] = Field(min_length=1, max_length=200)
    edges: list[Edge] = Field(max_length=400)


class Record(Strict):
    id: str
    type: Literal["LOG", "METRIC", "TRACE", "PROCESSING"]
    source: str = Field(min_length=1, max_length=2048)
    timestamp: str
    data: "RecordData"
    availability: Literal["AVAILABLE", "UNAVAILABLE"]


class RecordData(Strict):
    summary: str = Field(min_length=1, max_length=2048)
    reference: str = Field(min_length=1, max_length=2048)


Record.model_rebuild()


class Evidence(Strict):
    incidentId: str
    targetOrderId: str
    records: list[Record] = Field(max_length=100)


class AnalysisRequest(Strict):
    requestId: str
    incidentId: str
    targetOrderId: str
    traceIds: list[str] = Field(max_length=10)
    evidence: Evidence
    graph: Graph
    allowedActionIds: list[str] = Field(max_length=2)


class ProviderFault(Strict):
    mode: Literal["none", "invalid", "timeout", "unavailable"]
    count: int = Field(default=1, ge=1, le=20)


class AnalysisMode(Strict):
    mode: Literal["rules", "llm"]
