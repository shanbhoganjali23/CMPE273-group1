from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Item(Strict):
    itemId: str = Field(min_length=1, max_length=2048)
    quantity: int = Field(ge=1, le=100)


class Context(Strict):
    traceparent: str
    tracestate: str | None = Field(default=None, min_length=1, max_length=512)


class OrderEvent(Strict):
    """message.schema.json. `context` is optional here so a lost context is recorded as a gap instead of
    quarantining the business message."""
    schemaVersion: int = Field(ge=1, le=1)
    eventId: str
    eventType: str = Field(pattern="^order.created$")
    orderId: str
    occurredAt: str
    attempt: int = Field(ge=1, le=3)
    reservationGeneration: int = Field(ge=0)
    context: dict | None = None
    payload: Item


class WorkerFault(Strict):
    mode: str = Field(pattern="^(none|pause)$")
    ttlSeconds: int = Field(ge=1, le=300)
