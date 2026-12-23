// Author: Animesh Kumar Dubey
package com.animesh.exam.support;

import static org.assertj.core.api.Assertions.assertThat;

import com.animesh.exam.support.PriorityGuard.Lane;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import jakarta.servlet.FilterChain;
import java.util.ArrayList;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

class PriorityGuardTest {
    private static final String SAVE = "/v1/attempts/a/answers";
    private static final String MEASURE = "/v1/attempts/a/proctor/windows";
    private final SimpleMeterRegistry metrics = new SimpleMeterRegistry();
    private final PriorityGuard guard = new PriorityGuard(metrics, 3, 2, 1);

    @ParameterizedTest
    @CsvSource({"PUT,/v1/attempts/a/answers,ANSWERS", "POST,/v1/attempts/a/submit,ANSWERS", "GET,/v1/attempts/a,ANSWERS",
            "POST,/v1/exams/e/attempts,ANSWERS", "GET,/v1/exams/e/attempts/current,ANSWERS", "GET,/v1/exams/e,ANSWERS",
            "PUT,/v1/attempts/a/proctor/consent,ANSWERS", "GET,/v1/proctoring/notice,ANSWERS",
            "POST,/v1/attempts/a/proctor/windows,MEASUREMENTS", "GET,/v1/exams,OTHER", "POST,/v1/exams,OTHER",
            "GET,/v1/attempts/a/result,OTHER", "GET,/v1/policies/search,OTHER", "DELETE,/v1/question-banks/b,OTHER"})
    void knowsWhatARequestIsFor(String method, String path, Lane lane) {
        assertThat(PriorityGuard.laneOf(method, path)).isEqualTo(lane);
    }

    @Test
    void whenItIsBusyAnswersAreRefusedLast() throws Exception {
        List<Integer> answers = new ArrayList<>();
        // Each call is made from inside the one before it, so that they are all in progress together.
        send("GET", "/v1/exams", (r1, s1) -> {
            answers.add(send("GET", "/v1/reviews", null).getStatus());
            send("POST", MEASURE, (r2, s2) -> {
                answers.add(send("POST", MEASURE, null).getStatus());
                answers.add(send("PUT", SAVE, (r3, s3) -> {
                    MockHttpServletResponse full = send("PUT", SAVE, null);
                    answers.add(full.getStatus());
                    assertThat(full.getHeader("Retry-After")).isEqualTo("2");
                    assertThat(full.getContentAsString()).contains("\"BUSY\"");
                    answers.add(send("GET", "/actuator/health", null).getStatus());
                }).getStatus());
            });
        });
        assertThat(answers).containsExactly(503, 503, 503, 200, 200);
        assertThat(send("GET", "/v1/exams", null).getStatus()).as("all is over").isEqualTo(200);
        assertThat(metrics.get("exam.guard.refused").tag("lane", "answers").counter().count()).isEqualTo(1);
        assertThat(metrics.get("exam.guard.in.progress").gauge().value()).isZero();
    }

    private MockHttpServletResponse send(String method, String path, FilterChain work) {
        MockHttpServletResponse response = new MockHttpServletResponse();
        try {
            guard.doFilter(new MockHttpServletRequest(method, path), response, work == null ? (request, answer) -> { } : work);
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
        return response;
    }
}
