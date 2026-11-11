package edu.sjsu.cmpe273.agentmesh.common;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

@Component
public class SpanReporter {
    private static final Logger log = LoggerFactory.getLogger(SpanReporter.class);
    private final ExecutorService pool = Executors.newFixedThreadPool(2, runnable -> {
        Thread thread = new Thread(runnable, "span-reporter");
        thread.setDaemon(true);
        return thread;
    });
    private final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofMillis(500)).build();
    private final ObjectMapper mapper;
    private final String analysisUrl;
    private final String token;

    public SpanReporter(ObjectMapper mapper,
                        @Value("${agentmesh.analysis-url}") String analysisUrl,
                        @Value("${agentmesh.token}") String token) {
        this.mapper = mapper;
        this.analysisUrl = analysisUrl;
        this.token = token;
    }

    public void report(TraceContext span, String service, String operation, String kind, String status,
                       String eventId, String orderId, boolean contextPreserved, String remoteTraceId) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("traceId", span.traceId());
        body.put("spanId", span.spanId());
        body.put("parentSpanId", span.parentSpanId());
        body.put("service", service);
        body.put("operation", operation);
        body.put("kind", kind);
        body.put("status", status);
        body.put("eventId", eventId);
        body.put("orderId", orderId);
        body.put("contextPreserved", contextPreserved);
        body.put("remoteTraceId", remoteTraceId);
        body.put("startedAt", Times.now());
        body.put("finishedAt", Times.now());
        pool.submit(() -> send(body));
    }

    private void send(Map<String, Object> body) {
        try {
            HttpRequest request = HttpRequest.newBuilder()
                    .uri(URI.create(analysisUrl + "/internal/spans"))
                    .timeout(Duration.ofSeconds(2))
                    .header("Authorization", "Bearer " + token)
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString(mapper.writeValueAsString(body)))
                    .build();
            http.send(request, HttpResponse.BodyHandlers.discarding());
        } catch (Exception ex) {
            log.warn("span report failed: {}", ex.toString());
        }
    }
}
