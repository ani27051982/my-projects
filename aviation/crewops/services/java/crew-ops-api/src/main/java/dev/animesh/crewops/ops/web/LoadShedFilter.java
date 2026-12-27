// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.web;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.EnumMap;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.regex.Pattern;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;

import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.web.filter.OncePerRequestFilter;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;

import dev.animesh.crewops.ops.config.OpsProperties.LoadShed;

/**
 * Prioritised load shedding. Every API request is given a priority and counted while it runs; when
 * too many run at once the least important work is refused first, with 429 and Retry-After, so the
 * requests that matter still get a database connection. It is 429 and not 503 because the gateway takes a
 * 503 for a failing service: it would send the refused read again and count it against the circuit breaker.
 * <ul>
 *   <li>{@link Priority#CRITICAL}: approve, reject, re-solve and change-request approvals (each also
 *       writes the audit chain). Never shed.</li>
 *   <li>{@link Priority#NORMAL}: other writes (open a scenario, raise a change request). Shed above
 *       the normal limit.</li>
 *   <li>{@link Priority#LOW}: reads such as the risk-board refresh, lists and details. Shed above the
 *       low limit, which is the lower of the two.</li>
 * </ul>
 * The SSE stream, probes, metrics and API docs are not counted. Admitted LOW and NORMAL requests carry
 * {@code RateLimit-Policy} and {@code RateLimit} (IETF draft 12) with the quota in concurrent requests.
 * Spring Framework 7's {@code @ConcurrencyLimit} caps one method and knows nothing of priorities, so the
 * gate is a servlet filter that sees the whole request mix.
 */
public final class LoadShedFilter extends OncePerRequestFilter {

    public enum Priority { CRITICAL, NORMAL, LOW, EXEMPT }

    private static final Pattern CRITICAL_PATH = Pattern.compile(
            "/api/v1/(scenarios/[^/]+/(approve|reject|resolve)|change-requests/[^/]+/approve)");

    private final AtomicInteger inFlight = new AtomicInteger();
    private final Map<Priority, Counter> shed = new EnumMap<>(Priority.class);
    private final boolean enabled;
    private final long retryAfterSeconds;
    private volatile int lowLimit;
    private volatile int normalLimit;

    public LoadShedFilter(LoadShed settings, MeterRegistry meters) {
        this.enabled = settings.enabled();
        this.retryAfterSeconds = Math.max(1, settings.retryAfter().toSeconds());
        this.lowLimit = settings.lowLimit();
        this.normalLimit = settings.normalLimit();
        for (Priority p : new Priority[] {Priority.NORMAL, Priority.LOW}) {
            shed.put(p, Counter.builder("crewops.loadshed.shed").tag("priority", p.name().toLowerCase())
                    .description("requests refused with 429 because crew-ops-api was overloaded").register(meters));
        }
        Gauge.builder("crewops.loadshed.in_flight", inFlight, AtomicInteger::get)
                .description("API requests running now, as counted by the load shedder").register(meters);
    }

    /** Changes both limits at run time (tests, or an operator through a future admin endpoint). */
    public void limits(int low, int normal) {
        this.lowLimit = low;
        this.normalLimit = normal;
    }

    public int inFlight() {
        return inFlight.get();
    }

    public static Priority classify(HttpServletRequest request) {
        String path = request.getRequestURI().substring(request.getContextPath().length());
        if (!path.startsWith("/api/v1/") || path.equals("/api/v1/stream")) {
            return Priority.EXEMPT;
        }
        String method = request.getMethod();
        if ("GET".equals(method) || "HEAD".equals(method) || "OPTIONS".equals(method)) {
            return Priority.LOW;
        }
        return CRITICAL_PATH.matcher(path).matches() ? Priority.CRITICAL : Priority.NORMAL;
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        Priority priority = enabled ? classify(request) : Priority.EXEMPT;
        if (priority == Priority.EXEMPT) {
            chain.doFilter(request, response);
            return;
        }
        int running = inFlight.incrementAndGet();
        try {
            int limit = priority == Priority.LOW ? lowLimit : normalLimit;
            if (priority != Priority.CRITICAL) {
                if (running > limit) {
                    shed.get(priority).increment();
                    refuse(response, priority, limit);
                    return;
                }
                String policy = priority == Priority.LOW ? "reads" : "writes";
                response.setHeader("RateLimit-Policy", "\"%s\";q=%d;qu=\"concurrent-requests\"".formatted(policy, limit));
                response.setHeader("RateLimit", "\"%s\";r=%d".formatted(policy, Math.max(0, limit - running)));
            }
            chain.doFilter(request, response);
        } finally {
            inFlight.decrementAndGet();
        }
    }

    private void refuse(HttpServletResponse response, Priority priority, int limit) throws IOException {
        String policy = priority == Priority.LOW ? "reads" : "writes";
        response.setStatus(HttpStatus.TOO_MANY_REQUESTS.value());
        response.setHeader(HttpHeaders.RETRY_AFTER, Long.toString(retryAfterSeconds));
        response.setHeader("RateLimit-Policy", "\"%s\";q=%d;qu=\"concurrent-requests\"".formatted(policy, limit));
        response.setHeader("RateLimit", "\"%s\";r=0;t=%d".formatted(policy, retryAfterSeconds));
        response.setContentType(MediaType.APPLICATION_PROBLEM_JSON_VALUE);
        response.setCharacterEncoding(StandardCharsets.UTF_8.name());
        response.getWriter().write("""
                {"type":"about:blank","title":"Too Many Requests","status":429,\
                "detail":"crew-ops-api is overloaded; this %s-priority request was shed, try again shortly",\
                "priority":"%s"}""".formatted(priority.name().toLowerCase(), priority.name()));
    }
}
