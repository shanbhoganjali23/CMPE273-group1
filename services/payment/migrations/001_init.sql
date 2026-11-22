CREATE TABLE payments (
    order_id UUID PRIMARY KEY,
    payment_id UUID NOT NULL,
    item_id VARCHAR(2048) NOT NULL,
    quantity INT NOT NULL CHECK (quantity >= 1),
    payload_hash CHAR(64) NOT NULL,
    status VARCHAR(16) NOT NULL CHECK (status IN ('SUCCEEDED','FAILED','UNKNOWN')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE payment_events (
    id BIGSERIAL PRIMARY KEY,
    ts TIMESTAMPTZ NOT NULL DEFAULT now(),
    order_id UUID,
    outcome VARCHAR(16) NOT NULL CHECK (outcome IN ('OK','ERROR','DUPLICATE')),
    duration_ms INT NOT NULL DEFAULT 0,
    error_code TEXT
);
CREATE INDEX payment_events_ts ON payment_events(ts);
