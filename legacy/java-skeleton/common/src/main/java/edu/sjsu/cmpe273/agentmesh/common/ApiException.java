package edu.sjsu.cmpe273.agentmesh.common;

public class ApiException extends RuntimeException {
    private final int status;
    private final String code;
    private final boolean retryable;

    public ApiException(int status, String code, String message, boolean retryable) {
        super(message);
        this.status = status;
        this.code = code;
        this.retryable = retryable;
    }

    public int status() {
        return status;
    }

    public String code() {
        return code;
    }

    public boolean retryable() {
        return retryable;
    }

    public static ApiException badRequest(String message) {
        return new ApiException(400, "BAD_REQUEST", message, false);
    }

    public static ApiException unauthorized(String message) {
        return new ApiException(401, "UNAUTHENTICATED", message, false);
    }

    public static ApiException forbidden(String message) {
        return new ApiException(403, "FORBIDDEN", message, false);
    }

    public static ApiException notFound(String message) {
        return new ApiException(404, "NOT_FOUND", message, false);
    }

    public static ApiException conflict(String message) {
        return new ApiException(409, "CONFLICT", message, false);
    }

    public static ApiException unprocessable(String message) {
        return new ApiException(422, "UNPROCESSABLE", message, false);
    }

    public static ApiException badGateway(String message) {
        return new ApiException(502, "INVALID_OUTPUT", message, true);
    }

    public static ApiException unavailable(String message) {
        return new ApiException(503, "UNAVAILABLE", message, true);
    }

    public static ApiException timeout(String message) {
        return new ApiException(504, "DEADLINE_EXCEEDED", message, true);
    }
}
