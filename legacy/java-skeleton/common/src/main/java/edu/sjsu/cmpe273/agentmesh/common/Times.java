package edu.sjsu.cmpe273.agentmesh.common;

import java.time.Instant;
import java.time.temporal.ChronoUnit;

public final class Times {
    private Times() {}

    public static String now() {
        return Instant.now().truncatedTo(ChronoUnit.SECONDS).toString();
    }
}
