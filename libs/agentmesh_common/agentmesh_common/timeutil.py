import uuid
from datetime import datetime, timezone

NS = uuid.UUID("6f1c3b52-8a0f-4c36-9b0e-2c1f1f3a9a11")


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt) -> str | None:
    """UTC RFC3339 with trailing Z (contract Timestamp)."""
    if dt is None:
        return None
    if isinstance(dt, str):
        return dt
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def parse_iso(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def det_uuid(*parts) -> str:
    """Deterministic UUID so that redeliveries/retries produce identical identifiers."""
    return str(uuid.uuid5(NS, "|".join(str(p) for p in parts)))
