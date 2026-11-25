from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Item(Strict):
    itemId: str = Field(min_length=1, max_length=2048)
    quantity: int = Field(ge=1, le=100)


class Outcome(Strict):
    outcomeId: str
    eventId: str
    reservationGeneration: int = Field(ge=0)
    attempt: int = Field(ge=1, le=3)
    result: Literal["SUCCEEDED", "FAILED", "UNKNOWN"]
    paymentOrderId: str


class Retry(Strict):
    recoveryAttemptId: str
    expectedVersion: int = Field(ge=0)


class PropagationConfig(Strict):
    enabled: bool
