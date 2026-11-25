import pytest

from agentmesh_common import idempotency, tracing
from agentmesh_common.errors import ApiError
from agentmesh_common.timeutil import det_uuid, iso


def test_payload_hash_is_order_independent_and_sensitive():
    assert idempotency.payload_hash({"a": 1, "b": 2}) == idempotency.payload_hash({"b": 2, "a": 1})
    assert idempotency.payload_hash({"a": 1}) != idempotency.payload_hash({"a": 2})


@pytest.mark.parametrize("key", [None, "", "   ", "x" * 129])
def test_idempotency_key_validation(key):
    with pytest.raises(ApiError) as e:
        idempotency.require_key(key)
    assert e.value.status == 400


def test_unwrap_restores_error_status():
    with pytest.raises(ApiError) as e:
        idempotency.unwrap(409, ApiError.conflict("x", "C").body())
    assert e.value.status == 409 and e.value.code == "C"
    assert idempotency.unwrap(200, {"ok": 1}) == {"ok": 1}


def test_deterministic_uuid_is_stable():
    assert det_uuid("e", 1, "SUCCEEDED") == det_uuid("e", 1, "SUCCEEDED") != det_uuid("e", 2, "SUCCEEDED")


def test_iso_has_utc_z_suffix():
    from datetime import datetime, timezone
    assert iso(datetime(2026, 1, 2, 3, 4, 5, 678000, tzinfo=timezone.utc)) == "2026-01-02T03:04:05.678Z"


def test_traceparent_roundtrip_through_message_context():
    with tracing.start_span("producer") as span:
        carrier = tracing.inject()
        trace_id = tracing.current_trace_id()
    assert tracing.valid_traceparent(carrier["traceparent"])
    ctx = tracing.extract(carrier)
    with tracing.start_span("consumer", parent=ctx) as child:
        assert tracing.current_trace_id() == trace_id  # same trace continues across the "broker"
        assert child.parent.span_id == span.get_span_context().span_id


@pytest.mark.parametrize("bad", [None, {}, {"traceparent": "garbage"}, {"traceparent": "00-" + "0" * 32 + "-" + "1" * 16 + "-01"},
                                 {"traceparent": "00-" + "a" * 32 + "-" + "0" * 16 + "-01"}])
def test_invalid_or_missing_context_is_not_extracted(bad):
    assert tracing.extract(bad) is None


def test_tracestate_is_carried():
    ctx = tracing.extract({"traceparent": "00-" + "a" * 32 + "-" + "b" * 16 + "-01", "tracestate": "vendor=1"})
    with tracing.start_span("c", parent=ctx):
        assert tracing.inject().get("tracestate") == "vendor=1"
