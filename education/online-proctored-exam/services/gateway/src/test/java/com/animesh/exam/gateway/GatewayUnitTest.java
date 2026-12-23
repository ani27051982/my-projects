// Author: Animesh Kumar Dubey
package com.animesh.exam.gateway;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatCode;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;

import com.animesh.exam.gateway.LimitSettings.Limit;
import io.micrometer.tracing.Tracer;
import java.net.ConnectException;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.http.HttpStatus;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.mock.http.server.reactive.MockServerHttpRequest;
import org.springframework.mock.web.server.MockServerWebExchange;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

class GatewayUnitTest {
    private final NoAnswerHandler handler = new NoAnswerHandler();

    private static MockServerWebExchange exchange() {
        return MockServerWebExchange.from(MockServerHttpRequest.get("/api/v1/exams"));
    }

    /** The same list as in the exam service's PriorityGuardTest. */
    @ParameterizedTest
    @CsvSource({"PUT,/api/v1/attempts/a/answers,ANSWERS", "POST,/api/v1/attempts/a/submit,ANSWERS", "GET,/api/v1/attempts/a,ANSWERS",
            "POST,/api/v1/exams/e/attempts,ANSWERS", "GET,/api/v1/exams/e/attempts/current,ANSWERS", "GET,/api/v1/exams/e,ANSWERS",
            "PUT,/api/v1/attempts/a/proctor/consent,ANSWERS", "GET,/api/v1/proctoring/notice,ANSWERS",
            "POST,/api/v1/attempts/a/proctor/windows,MEASUREMENTS", "GET,/api/v1/exams,OTHER", "POST,/api/v1/exams,OTHER",
            "GET,/api/v1/attempts/a/result,OTHER", "GET,/api/v1/policies/search,OTHER", "DELETE,/api/v1/question-banks/b,OTHER"})
    void knowsWhatARequestIsFor(String method, String path, Lane lane) {
        assertThat(Lane.of(method, path)).isEqualTo(lane);
    }

    @Test
    void aBucketFillsSteadilyAndNeverAboveItsSize() {
        TokenBucket bucket = new TokenBucket(new Limit(0.5, 2), 0);
        assertThat(bucket.take(0)).isZero();
        assertThat(bucket.take(0)).isZero();
        assertThat(bucket.take(0)).as("one token takes two seconds").isEqualTo(2);
        assertThat(bucket.take(TimeUnit.SECONDS.toNanos(1))).isEqualTo(1);
        assertThat(bucket.take(TimeUnit.SECONDS.toNanos(2))).isZero();
        long muchLater = TimeUnit.HOURS.toNanos(1);
        assertThat(bucket.take(muchLater)).isZero();
        assertThat(bucket.take(muchLater)).isZero();
        assertThat(bucket.take(muchLater)).as("an hour's rest still gives only two").isPositive();
    }

    @Test
    void onlyAMissingAnswerIsExplainedHere() {
        MockServerWebExchange refused = exchange();
        handler.handle(refused, new ConnectException("refused")).block();
        assertThat(refused.getResponse().getStatusCode()).isEqualTo(HttpStatus.SERVICE_UNAVAILABLE);

        for (Throwable other : new Throwable[] {new IllegalStateException("a mistake"), new ResponseStatusException(HttpStatus.NOT_FOUND)}) {
            Mono<Void> passedOn = handler.handle(exchange(), other);
            assertThatThrownBy(passedOn::block).isSameAs(other);
        }
        MockServerWebExchange started = exchange();
        started.getResponse().setComplete().block();
        ConnectException late = new ConnectException("in the middle of the answer");
        assertThatThrownBy(() -> handler.handle(started, late).block()).hasRootCause(late);
    }

    @Test
    void withoutTracingThereIsNoTraceId() {
        MockServerWebExchange exchange = exchange();
        new IdentityFilter(mock(Tracer.class), new MockEnvironment()).filter(exchange, next -> Mono.empty()).block();
        assertThat(exchange.getResponse().getHeaders().containsHeader(IdentityFilter.TRACE_HEADER)).isFalse();
    }

    @Test
    void startsWithItsOwnSettings() {
        assertThatCode(() -> GatewayApplication.main(new String[] {"--server.port=0", "--management.server.port=0",
                "--spring.profiles.active=local"})).doesNotThrowAnyException();
    }
}
