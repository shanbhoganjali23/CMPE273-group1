package edu.sjsu.cmpe273.agentmesh.common;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.Duration;
import java.util.Map;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatusCode;
import org.springframework.http.MediaType;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

@Component
public class ServiceClient {
    private final ObjectMapper mapper;
    private final String token;

    public ServiceClient(ObjectMapper mapper, @Value("${agentmesh.token}") String token) {
        this.mapper = mapper;
        this.token = token;
    }

    public Map<String, Object> post(String baseUrl, String path, Object body, String idempotencyKey,
                                    TraceContext trace, Duration readTimeout) {
        return exchange("POST", baseUrl, path, body, idempotencyKey, trace, readTimeout);
    }

    public Map<String, Object> put(String baseUrl, String path, Object body, String idempotencyKey,
                                   TraceContext trace, Duration readTimeout) {
        return exchange("PUT", baseUrl, path, body, idempotencyKey, trace, readTimeout);
    }

    public Map<String, Object> get(String baseUrl, String path, TraceContext trace, Duration readTimeout) {
        return exchange("GET", baseUrl, path, null, null, trace, readTimeout);
    }

    private Map<String, Object> exchange(String method, String baseUrl, String path, Object body, String idempotencyKey,
                                         TraceContext trace, Duration readTimeout) {
        JdkClientHttpRequestFactory factory = new JdkClientHttpRequestFactory();
        factory.setReadTimeout(readTimeout);
        RestClient client = RestClient.builder().baseUrl(baseUrl).requestFactory(factory).build();
        try {
            RestClient.RequestBodySpec spec = client.method(org.springframework.http.HttpMethod.valueOf(method))
                    .uri(path)
                    .accept(MediaType.APPLICATION_JSON)
                    .header("Authorization", "Bearer " + token);
            if (idempotencyKey != null) {
                spec = spec.header("Idempotency-Key", idempotencyKey);
            }
            if (trace != null) {
                spec = spec.header("traceparent", trace.traceparent());
                if (trace.tracestate() != null) {
                    spec = spec.header("tracestate", trace.tracestate());
                }
            }
            String raw;
            if (body != null) {
                raw = spec.contentType(MediaType.APPLICATION_JSON).body(body).retrieve().body(String.class);
            } else {
                raw = spec.retrieve().body(String.class);
            }
            if (raw == null || raw.isBlank()) {
                return Map.of();
            }
            return mapper.readValue(raw, mapper.getTypeFactory().constructMapType(Map.class, String.class, Object.class));
        } catch (RestClientResponseException ex) {
            throw translate(ex);
        } catch (ApiException ex) {
            throw ex;
        } catch (Exception ex) {
            if (ex.getCause() instanceof java.net.http.HttpTimeoutException || ex instanceof java.net.http.HttpTimeoutException) {
                throw ApiException.timeout("Downstream call exceeded its deadline.");
            }
            String text = ex.toString().toLowerCase();
            if (text.contains("timeout") || text.contains("timed out")) {
                throw ApiException.timeout("Downstream call exceeded its deadline.");
            }
            throw ApiException.unavailable("Downstream service is unavailable.");
        }
    }

    private ApiException translate(RestClientResponseException ex) {
        HttpStatusCode status = ex.getStatusCode();
        String message = "Downstream request failed.";
        try {
            Map<?, ?> parsed = mapper.readValue(ex.getResponseBodyAsString(), Map.class);
            if (parsed.get("message") instanceof String text && !text.isBlank()) {
                message = text;
            }
        } catch (Exception ignored) {
            message = "Downstream request failed with status " + status.value() + ".";
        }
        if (status.value() == 409) {
            return ApiException.conflict(message);
        }
        if (status.value() == 404) {
            return ApiException.notFound(message);
        }
        if (status.value() == 422) {
            return ApiException.unprocessable(message);
        }
        if (status.value() == 400) {
            return ApiException.badRequest(message);
        }
        if (status.value() == 504) {
            return ApiException.timeout(message);
        }
        if (status.value() >= 500) {
            return ApiException.unavailable(message);
        }
        return new ApiException(status.value(), "DOWNSTREAM", message, status.value() >= 500);
    }
}
