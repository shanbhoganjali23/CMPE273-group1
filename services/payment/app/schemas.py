from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Item(Strict):
    itemId: str = Field(min_length=1, max_length=2048)
    quantity: int = Field(ge=1, le=100)


class PaymentRequest(Strict):
    orderId: str
    item: Item


class PaymentFault(Strict):
    mode: str = Field(pattern="^(none|error|latency)$")
    ttlSeconds: int = Field(ge=1, le=300)
    latencyMs: int | None = Field(default=None, ge=0, le=5000)
