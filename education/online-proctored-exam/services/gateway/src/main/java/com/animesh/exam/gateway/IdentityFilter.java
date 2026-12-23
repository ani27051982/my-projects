// Author: Animesh Kumar Dubey
package com.animesh.exam.gateway;

import io.micrometer.tracing.Span;
import io.micrometer.tracing.Tracer;
import java.util.List;
import org.springframework.core.Ordered;
import org.springframework.core.env.Environment;
import org.springframework.core.env.Profiles;
import org.springframework.http.HttpHeaders;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ServerWebExchange;
import org.springframework.web.server.WebFilter;
import org.springframework.web.server.WebFilterChain;
import reactor.core.publisher.Mono;

/**
 * Removes the headers that name a demo user, except on your own computer: who the caller is comes from the
 * signed token alone. Also tells every caller the trace id of their request.
 */
@Component
class IdentityFilter implements WebFilter, Ordered {
    static final String TRACE_HEADER = "X-Trace-Id";
    private static final List<String> DEMO_HEADERS = List.of("X-Tenant-ID", "X-User-ID", "X-User-Role");
    private final Tracer tracer;
    private final boolean demoUsers;

    IdentityFilter(Tracer tracer, Environment environment) {
        this.tracer = tracer;
        this.demoUsers = environment.acceptsProfiles(Profiles.of("local & !prod"));
    }

    static String demoUser(HttpHeaders headers) {
        return headers.getFirst("X-Tenant-ID") + "/" + headers.getFirst("X-User-ID");
    }

    /** Before Spring Security, so that a refused request carries a trace id too. */
    @Override
    public int getOrder() { return -200; }

    @Override
    public Mono<Void> filter(ServerWebExchange exchange, WebFilterChain chain) {
        Span span = tracer.currentSpan();
        if (span != null) exchange.getResponse().getHeaders().set(TRACE_HEADER, span.context().traceId());
        if (demoUsers) return chain.filter(exchange);
        ServerHttpRequest cleaned = exchange.getRequest().mutate().headers(h -> DEMO_HEADERS.forEach(h::remove)).build();
        return chain.filter(exchange.mutate().request(cleaned).build());
    }
}
