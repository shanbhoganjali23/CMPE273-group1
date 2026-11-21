CREATE TABLE spans (
    trace_id CHAR(32) NOT NULL,
    span_id CHAR(16) NOT NULL,
    parent_span_id CHAR(16),
    service TEXT NOT NULL,
    operation TEXT NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    event_id UUID,
    order_id UUID,
    context_preserved BOOLEAN,
    remote_trace_id CHAR(32),
    started_at TIMESTAMPTZ NOT NULL,
    finished_at TIMESTAMPTZ NOT NULL,
    attributes JSONB NOT NULL DEFAULT '{}',
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (trace_id, span_id)
);
CREATE INDEX spans_event ON spans(event_id) WHERE event_id IS NOT NULL;
CREATE INDEX spans_order ON spans(order_id) WHERE order_id IS NOT NULL;
CREATE INDEX spans_started ON spans(started_at DESC);
