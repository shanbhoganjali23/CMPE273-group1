CREATE TABLE orders (
    order_id UUID PRIMARY KEY,
    client_key VARCHAR(128) NOT NULL UNIQUE,
    payload_hash CHAR(64) NOT NULL,
    item_id VARCHAR(2048) NOT NULL,
    quantity INT NOT NULL CHECK (quantity BETWEEN 1 AND 100),
    status VARCHAR(16) NOT NULL CHECK (status IN ('PENDING','PROCESSING','COMPLETED','FAILED','REVIEW_REQUIRED')),
    trace_id CHAR(32) NOT NULL,
    origin_context JSONB NOT NULL,
    reservation_generation INT NOT NULL DEFAULT 0 CHECK (reservation_generation >= 0),
    attempt INT NOT NULL DEFAULT 1 CHECK (attempt BETWEEN 1 AND 3),
    version INT NOT NULL DEFAULT 0 CHECK (version >= 0),
    current_event_id UUID,
    last_error TEXT,
    acceptance JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX orders_created ON orders(created_at DESC);
CREATE INDEX orders_status ON orders(status);

CREATE TABLE outbox_events (
    event_id UUID PRIMARY KEY,
    order_id UUID NOT NULL REFERENCES orders(order_id),
    event JSONB NOT NULL,
    origin_context JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at TIMESTAMPTZ,
    publish_attempts INT NOT NULL DEFAULT 0,
    last_error TEXT
);
CREATE INDEX outbox_unpublished ON outbox_events(created_at) WHERE published_at IS NULL;

CREATE TABLE order_outcomes (
    outcome_id UUID PRIMARY KEY,
    order_id UUID NOT NULL REFERENCES orders(order_id),
    event_id UUID NOT NULL,
    reservation_generation INT NOT NULL,
    attempt INT NOT NULL,
    result VARCHAR(16) NOT NULL,
    request_hash CHAR(64) NOT NULL,
    response JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE recovery_attempts (
    attempt_id UUID PRIMARY KEY,
    order_id UUID NOT NULL REFERENCES orders(order_id),
    from_generation INT NOT NULL,
    to_generation INT NOT NULL,
    resolution VARCHAR(32) NOT NULL,
    response JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
