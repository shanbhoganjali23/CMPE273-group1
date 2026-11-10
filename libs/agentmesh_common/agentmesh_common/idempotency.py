"""Idempotency-Key handling: same key + same payload returns the stored response; changed payload is 409."""
import hashlib
import json

from .errors import ApiError


def require_key(key: str | None) -> str:
    if key is None or not key.strip() or len(key) > 128:
        raise ApiError.bad_request("Idempotency-Key must be 1 to 128 characters.")
    return key


def payload_hash(payload) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def lock(cur, operation: str, key: str):
    cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{operation}:{key}",))


def lookup(cur, operation: str, key: str, phash: str):
    cur.execute("SELECT payload_hash, status_code, response_body FROM idempotency WHERE operation=%s AND idem_key=%s",
                (operation, key))
    row = cur.fetchone()
    if row is None:
        return None
    if row["payload_hash"].strip() != phash:
        raise ApiError.conflict("Idempotency-Key was reused with a different payload.", "IDEMPOTENCY_KEY_REUSED")
    return row["status_code"], json.loads(row["response_body"])


def store(cur, operation: str, key: str, phash: str, status: int, body):
    cur.execute("INSERT INTO idempotency(operation, idem_key, payload_hash, status_code, response_body) "
                "VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (operation, key, phash, status, json.dumps(body, default=str)))


def run(db, operation: str, key: str | None, payload, handler):
    """Execute handler(cur) -> (status, body) atomically with recording of its response.

    Deterministic 4xx ApiErrors raised by the handler are recorded and replayed; their partial writes
    are rolled back to a savepoint. Transient errors (5xx) are never recorded.
    """
    key = require_key(key)
    phash = payload_hash(payload)
    with db.tx() as cur:
        lock(cur, operation, key)
        found = lookup(cur, operation, key, phash)
        if found:
            return found
        try:
            with cur.connection.transaction():
                status, body = handler(cur)
        except ApiError as err:
            if err.status in (409, 422):
                status, body = err.status, err.body()
            else:
                raise
        store(cur, operation, key, phash, status, body)
        return status, body


def unwrap(status: int, body):
    """Turn a recorded error response back into an ApiError so replays keep their HTTP status."""
    if status >= 400:
        raise ApiError(status, body["code"], body["message"], body.get("retryable", False))
    return body
