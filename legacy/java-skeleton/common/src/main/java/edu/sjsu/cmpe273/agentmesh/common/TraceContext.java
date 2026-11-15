package edu.sjsu.cmpe273.agentmesh.common;

import java.security.SecureRandom;
import java.util.regex.Pattern;

public final class TraceContext {
    public static final Pattern TRACEPARENT = Pattern.compile(
            "^00-(?!0{32}-)[0-9a-f]{32}-(?!0{16}-)[0-9a-f]{16}-[0-9a-f]{2}$");

    private static final SecureRandom RANDOM = new SecureRandom();

    private final String traceId;
    private final String spanId;
    private final String parentSpanId;
    private final String tracestate;
    private final boolean preserved;

    public TraceContext(String traceId, String spanId, String parentSpanId, String tracestate, boolean preserved) {
        this.traceId = traceId;
        this.spanId = spanId;
        this.parentSpanId = parentSpanId;
        this.tracestate = tracestate;
        this.preserved = preserved;
    }

    public static TraceContext start(String traceparent, String tracestate) {
        String state = cleanState(tracestate);
        if (traceparent != null && TRACEPARENT.matcher(traceparent).matches()) {
            return new TraceContext(traceparent.substring(3, 35), newSpanId(), traceparent.substring(36, 52), state, true);
        }
        return new TraceContext(newTraceId(), newSpanId(), null, state, false);
    }

    public TraceContext child() {
        return new TraceContext(traceId, newSpanId(), spanId, tracestate, preserved);
    }

    public String traceparent() {
        return "00-" + traceId + "-" + spanId + "-01";
    }

    public String traceId() {
        return traceId;
    }

    public String spanId() {
        return spanId;
    }

    public String parentSpanId() {
        return parentSpanId;
    }

    public String tracestate() {
        return tracestate;
    }

    public boolean preserved() {
        return preserved;
    }

    public static String newTraceId() {
        return randomHex(16);
    }

    public static String newSpanId() {
        return randomHex(8);
    }

    private static String cleanState(String tracestate) {
        if (tracestate == null || tracestate.isBlank()) {
            return null;
        }
        if (tracestate.length() > 512) {
            return null;
        }
        return tracestate.trim();
    }

    private static String randomHex(int bytes) {
        byte[] buffer = new byte[bytes];
        String hex;
        do {
            RANDOM.nextBytes(buffer);
            StringBuilder builder = new StringBuilder(bytes * 2);
            for (byte b : buffer) {
                builder.append(String.format("%02x", b));
            }
            hex = builder.toString();
        } while (hex.chars().allMatch(ch -> ch == '0'));
        return hex;
    }
}
