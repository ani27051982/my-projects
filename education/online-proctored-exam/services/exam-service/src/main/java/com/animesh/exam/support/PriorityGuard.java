// Author: Animesh Kumar Dubey
package com.animesh.exam.support;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.EnumMap;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.regex.Pattern;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * Decides who waits when there is too much to do. Requests in progress are counted, and each lane has its
 * own limit: lists, marking and searches are refused first, then measurements, and answers last. The
 * browser waits and sends a refused request again.
 */
@Component
@Order(Ordered.HIGHEST_PRECEDENCE + 10)
public class PriorityGuard extends OncePerRequestFilter {
    private static final String REFUSED = """
            {"error":{"code":"BUSY","message":"the service is busy; try again in a moment"}}""";
    private static final Pattern MEASUREMENTS = Pattern.compile("POST /v1/attempts/[^/]+/proctor/windows");
    /** Starting, loading the exam, saving, submitting, and the choices about proctoring. */
    private static final Pattern ANSWERS = Pattern.compile("GET /v1/exams/[^/]+(/attempts/current)?"
            + "|POST /v1/exams/[^/]+/attempts|GET /v1/attempts/[^/]+|PUT /v1/attempts/[^/]+/answers"
            + "|POST /v1/attempts/[^/]+/submit|(GET|PUT|DELETE) /v1/attempts/[^/]+/proctor(/consent)?"
            + "|GET /v1/proctoring/notice");

    private final AtomicInteger inProgress = new AtomicInteger();
    private final Map<Lane, Integer> limits;
    private final Map<Lane, Counter> refused = new EnumMap<>(Lane.class);

    public PriorityGuard(MeterRegistry metrics, @Value("${exam.guard.answers:64}") int answers,
            @Value("${exam.guard.measurements:48}") int measurements, @Value("${exam.guard.other:32}") int other) {
        limits = Map.of(Lane.ANSWERS, answers, Lane.MEASUREMENTS, measurements, Lane.OTHER, other);
        for (Lane lane : Lane.values()) {
            refused.put(lane, Counter.builder("exam.guard.refused").tag("lane", lane.name().toLowerCase())
                    .description("Requests refused because the service was busy").register(metrics));
        }
        Gauge.builder("exam.guard.in.progress", inProgress, AtomicInteger::get).register(metrics);
    }

    public enum Lane { ANSWERS, MEASUREMENTS, OTHER }

    static Lane laneOf(String method, String path) {
        String request = method + " " + path;
        if (ANSWERS.matcher(request).matches()) return Lane.ANSWERS;
        return MEASUREMENTS.matcher(request).matches() ? Lane.MEASUREMENTS : Lane.OTHER;
    }

    /** Health checks and metrics must answer above all when the service is busy. */
    @Override
    protected boolean shouldNotFilter(HttpServletRequest request) {
        return request.getRequestURI().startsWith("/actuator/");
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        Lane lane = laneOf(request.getMethod(), request.getRequestURI());
        try {
            if (inProgress.incrementAndGet() > limits.get(lane)) {
                refused.get(lane).increment();
                refuse(response);
                return;
            }
            chain.doFilter(request, response);
        } finally {
            inProgress.decrementAndGet();
        }
    }

    private static void refuse(HttpServletResponse response) throws IOException {
        response.setStatus(HttpServletResponse.SC_SERVICE_UNAVAILABLE);
        response.setHeader("Retry-After", "2");
        response.setContentType(MediaType.APPLICATION_JSON_VALUE);
        response.getWriter().write(REFUSED);
    }
}
