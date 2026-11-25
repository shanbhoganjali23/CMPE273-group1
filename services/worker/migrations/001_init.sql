CREATE TABLE processing_attempts (
    event_id UUID NOT NULL,
    attempt INT NOT NULL CHECK (attempt BETWEEN 1 AND 3),
    order_id UUID NOT NULL,
    reservation_generation INT NOT NULL,
    state VARCHAR(16) NOT NULL CHECK (state IN ('IN_PROGRESS','RETRY_PENDING','TERMINAL')),
    result VARCHAR(16),
    outcome_reported BOOLEAN NOT NULL DEFAULT FALSE,
    context_preserved BOOLEAN NOT NULL DEFAULT TRUE,
    last_error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (event_id, attempt)
);
CREATE TABLE failed_work (
    order_id UUID PRIMARY KEY,
    event_id UUID NOT NULL,
    reservation_generation INT NOT NULL,
    attempt INT NOT NULL,
    state VARCHAR(16) NOT NULL CHECK (state IN ('RETRY_PENDING','DEAD_LETTERED','REVIEW_REQUIRED')),
    last_error_code VARCHAR(2048) NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
