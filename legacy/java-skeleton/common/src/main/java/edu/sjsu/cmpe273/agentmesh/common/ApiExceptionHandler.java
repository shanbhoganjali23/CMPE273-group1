package edu.sjsu.cmpe273.agentmesh.common;

import java.util.Map;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

@RestControllerAdvice
public class ApiExceptionHandler {
    private static final Logger log = LoggerFactory.getLogger(ApiExceptionHandler.class);

    @ExceptionHandler(ApiException.class)
    public ResponseEntity<Map<String, Object>> api(ApiException ex) {
        return body(ex.status(), ex.code(), ex.getMessage(), ex.retryable());
    }

    @ExceptionHandler({HttpMessageNotReadableException.class, MethodArgumentNotValidException.class, IllegalArgumentException.class})
    public ResponseEntity<Map<String, Object>> bad(Exception ex) {
        return body(400, "BAD_REQUEST", "Request body is malformed or missing required fields.", false);
    }

    @ExceptionHandler(Exception.class)
    public ResponseEntity<Map<String, Object>> unexpected(Exception ex) {
        log.error("unhandled error", ex);
        return body(500, "INTERNAL", "The service could not complete the request.", true);
    }

    private static ResponseEntity<Map<String, Object>> body(int status, String code, String message, boolean retryable) {
        return ResponseEntity.status(status).body(Map.of(
                "code", code,
                "message", message,
                "retryable", retryable,
                "correlationId", UUID.randomUUID().toString()
        ));
    }
}
