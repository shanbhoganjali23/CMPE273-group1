"""Recovery action catalogue and policy. Mirrors contracts/action-catalog.json (extended, see docs/contract-extensions.md)."""
CATALOG = {
    "CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER": {
        "targetType": "ORDER", "requiresApproval": True,
        "steps": ["CLEAR_PAYMENT_FAULT", "RECONCILE_PAYMENT", "RE_RESERVE_IF_RELEASED", "RETRY_ORDER", "VERIFY_BUSINESS_RESULT"]},
    "RESUME_WORKER_CONSUMER": {
        "targetType": "ORDER", "requiresApproval": True,
        "steps": ["CLEAR_WORKER_PAUSE", "WAIT_FOR_QUEUE_DRAIN", "VERIFY_BUSINESS_RESULT"]},
}
# Which catalogue action the policy allows the AI to recommend for each incident kind (never more than one).
ALLOWED_BY_KIND = {
    "PAYMENT_ERRORS": ["CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER"],
    "PAYMENT_LATENCY": ["CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER"],
    "QUEUE_BACKLOG": ["RESUME_WORKER_CONSUMER"],
    "SERVICE_UNAVAILABLE": [],
}
KIND_TITLES = {
    "PAYMENT_ERRORS": "Payment errors", "PAYMENT_LATENCY": "High payment latency",
    "QUEUE_BACKLOG": "Queue backlog / consumer stopped", "SERVICE_UNAVAILABLE": "Service unavailable"}
