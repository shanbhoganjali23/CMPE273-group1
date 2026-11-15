package edu.sjsu.cmpe273.agentmesh.common;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import org.junit.jupiter.api.Test;

class TraceContextTest {
    @Test
    void continuesValidParent() {
        TraceContext span = TraceContext.start("00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01", "vendor=demo");
        assertEquals("4bf92f3577b34da6a3ce929d0e0e4736", span.traceId());
        assertEquals("00f067aa0ba902b7", span.parentSpanId());
        assertTrue(span.preserved());
        assertTrue(TraceContext.TRACEPARENT.matcher(span.traceparent()).matches());
        assertNotEquals("00f067aa0ba902b7", span.spanId());
    }

    @Test
    void rejectsMissingContextWithoutInventingParent() {
        TraceContext span = TraceContext.start("not-a-trace", null);
        assertFalse(span.preserved());
        assertNull(span.parentSpanId());
        assertTrue(TraceContext.TRACEPARENT.matcher(span.traceparent()).matches());
    }

    @Test
    void childKeepsTraceAndUsesCurrentSpanAsParent() {
        TraceContext root = TraceContext.start(null, null);
        TraceContext child = root.child();
        assertEquals(root.traceId(), child.traceId());
        assertEquals(root.spanId(), child.parentSpanId());
    }
}
