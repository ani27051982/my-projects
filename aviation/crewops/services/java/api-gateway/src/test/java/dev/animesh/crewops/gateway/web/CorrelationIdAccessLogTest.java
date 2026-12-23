// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway.web;

import static org.assertj.core.api.Assertions.assertThat;

import java.net.URI;
import java.util.List;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.springframework.cloud.gateway.route.Route;
import org.springframework.cloud.gateway.support.ServerWebExchangeUtils;
import org.springframework.http.HttpStatus;
import org.springframework.mock.http.server.reactive.MockServerHttpRequest;
import org.springframework.mock.web.server.MockServerWebExchange;
import org.springframework.web.server.WebFilterChain;

import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import reactor.core.publisher.Mono;

/** The gateway's access line: one per request with status and route, none when the access logger is off. */
class CorrelationIdAccessLogTest {

    private final Logger access = (Logger) LoggerFactory.getLogger("crewops.gateway.access");
    private final Level levelBefore = access.getLevel();
    private final ListAppender<ILoggingEvent> lines = new ListAppender<>();

    CorrelationIdAccessLogTest() {
        lines.start();
        access.addAppender(lines);
    }

    @AfterEach
    void restore() {
        access.detachAppender(lines);
        access.setLevel(levelBefore);
    }

    private static MockServerWebExchange exchange(String correlationId) {
        return MockServerWebExchange.from(MockServerHttpRequest.get("/api/v1/risks")
                .header(CorrelationIdFilter.HEADER, correlationId));
    }

    @Test
    void withTheAccessLoggerOffTheIdIsStillSetButNothingIsLogged() {
        access.setLevel(Level.WARN);
        MockServerWebExchange exchange = exchange("corr-off-1");
        WebFilterChain chain = ex -> ex.getResponse().setComplete();

        new CorrelationIdFilter().filter(exchange, chain).block();

        assertThat(exchange.getResponse().getHeaders().getFirst(CorrelationIdFilter.HEADER)).isEqualTo("corr-off-1");
        assertThat(lines.list).isEmpty();
    }

    @Test
    void aRoutedAnswerIsLoggedWithItsStatusAndRoute() {
        access.setLevel(Level.INFO);
        MockServerWebExchange exchange = exchange("corr-on-1");
        Route route = Route.async().id("crew-ops-api").uri(URI.create("http://crew-ops-api:8081"))
                .predicate(ex -> true).build();
        WebFilterChain chain = ex -> {
            ex.getAttributes().put(ServerWebExchangeUtils.GATEWAY_ROUTE_ATTR, route);
            ex.getResponse().setStatusCode(HttpStatus.OK);
            return ex.getResponse().setComplete();
        };

        new CorrelationIdFilter().filter(exchange, chain).block();

        assertThat(lines.list).singleElement().satisfies(e -> {
            assertThat(e.getFormattedMessage()).contains("GET /api/v1/risks status=200 route=crew-ops-api")
                    .endsWith("correlation_id=corr-on-1");
            assertThat(e.getKeyValuePairs()).anySatisfy(kv -> {
                assertThat(kv.key).isEqualTo("route");
                assertThat(kv.value).isEqualTo("crew-ops-api");
            });
        });
    }

    @Test
    void anUnroutedAnswerWithoutStatusIsLoggedWithDashes() {
        access.setLevel(Level.INFO);
        MockServerWebExchange exchange = exchange("bad id with spaces");

        new CorrelationIdFilter().filter(exchange, ex -> Mono.empty()).block();

        List<ILoggingEvent> events = lines.list;
        assertThat(events).singleElement().satisfies(e ->
                assertThat(e.getFormattedMessage()).contains("status=- route=-").doesNotContain("bad id"));
    }
}
