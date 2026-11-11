package edu.sjsu.cmpe273.agentmesh.common;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.List;
import java.util.Map;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class Idempotency {
    private final JdbcTemplate jdbc;
    private final ObjectMapper mapper;

    public Idempotency(JdbcTemplate jdbc, ObjectMapper mapper) {
        this.jdbc = jdbc;
        this.mapper = mapper;
    }

    public Stored find(String operation, String key, String payloadHash) {
        requireKey(key);
        List<Map<String, Object>> rows = jdbc.queryForList(
                "SELECT payload_hash, status_code, response_body FROM idempotency WHERE operation = ? AND idem_key = ?",
                operation, key);
        if (rows.isEmpty()) {
            return null;
        }
        String storedHash = String.valueOf(rows.get(0).get("payload_hash"));
        if (!storedHash.equals(payloadHash)) {
            throw ApiException.conflict("Idempotency key was reused with a different payload.");
        }
        return new Stored(((Number) rows.get(0).get("status_code")).intValue(), String.valueOf(rows.get(0).get("response_body")));
    }

    public void save(String operation, String key, String payloadHash, int status, Object body) {
        try {
            jdbc.update(
                    "INSERT INTO idempotency(operation, idem_key, payload_hash, status_code, response_body) VALUES (?,?,?,?,?)",
                    operation, key, payloadHash, status, write(body));
        } catch (DuplicateKeyException ex) {
            Stored existing = find(operation, key, payloadHash);
            if (existing == null) {
                throw ex;
            }
        }
    }

    public Object read(String json) {
        try {
            return mapper.readValue(json, Object.class);
        } catch (Exception ex) {
            throw new IllegalStateException(ex);
        }
    }

    private String write(Object body) {
        try {
            return mapper.writeValueAsString(body);
        } catch (Exception ex) {
            throw new IllegalStateException(ex);
        }
    }

    public static void requireKey(String key) {
        if (key == null || key.isBlank() || key.length() > 128) {
            throw ApiException.badRequest("Idempotency-Key must be 1 to 128 characters.");
        }
    }

    public record Stored(int status, String body) {}
}
