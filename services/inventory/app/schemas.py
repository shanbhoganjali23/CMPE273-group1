from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Item(Strict):
    itemId: str = Field(min_length=1, max_length=2048)
    quantity: int = Field(ge=1, le=100)


class ReservationRequest(Strict):
    orderId: str
    reservationGeneration: int = Field(ge=0)
    item: Item


class Release(Strict):
    reservationGeneration: int = Field(ge=0)
