"""Contract error model: {code, message, retryable, correlationId}."""
import uuid


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.status, self.code, self.message, self.retryable = status, code, message, retryable

    def body(self, correlation_id: str | None = None) -> dict:
        return {"code": self.code, "message": self.message[:2048] or "error", "retryable": self.retryable,
                "correlationId": correlation_id or str(uuid.uuid4())}

    @staticmethod
    def bad_request(msg): return ApiError(400, "BAD_REQUEST", msg)
    @staticmethod
    def unauthenticated(msg="Authentication is required."): return ApiError(401, "UNAUTHENTICATED", msg)
    @staticmethod
    def forbidden(msg="Not permitted."): return ApiError(403, "FORBIDDEN", msg)
    @staticmethod
    def not_found(msg="Resource not found."): return ApiError(404, "NOT_FOUND", msg)
    @staticmethod
    def conflict(msg, code="CONFLICT"): return ApiError(409, code, msg)
    @staticmethod
    def unprocessable(msg, code="UNPROCESSABLE"): return ApiError(422, code, msg)
    @staticmethod
    def invalid_output(msg): return ApiError(502, "INVALID_OUTPUT", msg, True)
    @staticmethod
    def unavailable(msg="Service unavailable.", code="UNAVAILABLE"): return ApiError(503, code, msg, True)
    @staticmethod
    def timeout(msg="Deadline exceeded."): return ApiError(504, "DEADLINE_EXCEEDED", msg, True)
