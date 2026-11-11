CREATE TABLE incidents (
    incident_id UUID PRIMARY KEY,
    kind VARCHAR(32) NOT NULL,
    correlation_key VARCHAR(128) NOT NULL,
    target_order_id UUID NOT NULL,
    status VARCHAR(24) NOT NULL CHECK (status IN ('OPEN','ANALYZING','AWAITING_APPROVAL','RECOVERING','VERIFYING','RESOLVED')),
    version INT NOT NULL DEFAULT 0,
    evidence JSONB NOT NULL,
    diagnosis JSONB,
    alert_count INT NOT NULL DEFAULT 1,
    last_alert_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at TIMESTAMPTZ
);
-- Correlation: only one unresolved incident per ongoing failure (kind + subject).
CREATE UNIQUE INDEX incidents_one_open_per_key ON incidents(correlation_key) WHERE status <> 'RESOLVED';
CREATE INDEX incidents_created ON incidents(created_at DESC);

CREATE TABLE incident_timeline (
    id BIGSERIAL PRIMARY KEY,
    incident_id UUID NOT NULL REFERENCES incidents(incident_id),
    ts TIMESTAMPTZ NOT NULL DEFAULT now(),
    event TEXT NOT NULL
);
CREATE INDEX incident_timeline_incident ON incident_timeline(incident_id, id);

CREATE TABLE recovery_actions (
    recovery_action_id UUID PRIMARY KEY,
    incident_id UUID NOT NULL REFERENCES incidents(incident_id),
    action_id VARCHAR(64) NOT NULL,
    target_order_id UUID NOT NULL,
    status VARCHAR(20) NOT NULL CHECK (status IN ('PENDING_APPROVAL','APPROVED','REJECTED','EXECUTING','VERIFYING','SUCCEEDED','FAILED','REVIEW_REQUIRED')),
    version INT NOT NULL DEFAULT 0,
    approver VARCHAR(2048),
    verification JSONB,
    checkpoint JSONB NOT NULL DEFAULT '{}',
    proposed_by VARCHAR(32) NOT NULL DEFAULT 'policy',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- At most one live recovery action per incident: duplicate requests cannot create duplicate effects.
CREATE UNIQUE INDEX one_live_action_per_incident ON recovery_actions(incident_id)
    WHERE status IN ('PENDING_APPROVAL','APPROVED','EXECUTING','VERIFYING');

CREATE TABLE action_audit (
    id BIGSERIAL PRIMARY KEY,
    recovery_action_id UUID NOT NULL REFERENCES recovery_actions(recovery_action_id),
    ts TIMESTAMPTZ NOT NULL DEFAULT now(),
    kind VARCHAR(16) NOT NULL,
    step VARCHAR(64) NOT NULL,
    outcome VARCHAR(16) NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX action_audit_action ON action_audit(recovery_action_id, id);
