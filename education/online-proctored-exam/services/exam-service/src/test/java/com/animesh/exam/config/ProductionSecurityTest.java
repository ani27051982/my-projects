// Author: Animesh Kumar Dubey
package com.animesh.exam.config;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.doReturn;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.animesh.exam.api.ExamController;
import com.animesh.exam.api.ReviewController;
import com.animesh.exam.domain.AccommodationService;
import com.animesh.exam.domain.ExamDocument;
import com.animesh.exam.domain.ExamDraft;
import com.animesh.exam.domain.ExamService;
import com.animesh.exam.policy.PolicySearchClient;
import com.animesh.exam.proctoring.ProctoringService;
import com.animesh.exam.review.ReviewService;
import com.animesh.exam.support.Caller;
import com.animesh.exam.support.TransactionRetry;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.webmvc.test.autoconfigure.WebMvcTest;
import org.springframework.context.annotation.Import;
import org.springframework.security.oauth2.jwt.BadJwtException;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;

/** Both profiles are on, as after a mistake in a deployment: the production rules must win. */
@WebMvcTest(controllers = {ExamController.class, ReviewController.class}, properties = "OIDC_ISSUER_URI=https://sign-in.example/realms/exam")
@ActiveProfiles({"prod", "local"})
@Import({ProductionSecurityConfiguration.class, LocalSecurityConfiguration.class, TransactionRetry.class,
        SimpleMeterRegistry.class, ClockConfiguration.class, ProductionSecurityTest.Seen.class})
class ProductionSecurityTest {
    @Autowired MockMvc mvc;
    @MockitoBean JwtDecoder decoder;
    @MockitoBean ExamService exams;
    @MockitoBean AccommodationService accommodations;
    @MockitoBean ReviewService reviews;
    @MockitoBean ProctoringService proctoring;
    @MockitoBean PolicySearchClient policies;

    @BeforeEach
    void tokens() {
        when(decoder.decode(any())).thenThrow(new BadJwtException("unknown"));
        for (String role : List.of("student", "instructor", "reviewer")) {
            token(role, Map.of("tenant_id", "north", "role", role));
        }
        token("no-role", Map.of("tenant_id", "north"));
        token("no-tenant", Map.of("role", "student"));
    }

    @Test
    void refusesCallsWithoutAValidToken() throws Exception {
        mvc.perform(get("/v1/exams")).andExpect(status().isUnauthorized());
        mvc.perform(get("/v1/exams").header("Authorization", "Bearer forged")).andExpect(status().isUnauthorized());
        mvc.perform(get("/v1/exams").header(Caller.TENANT_HEADER, "north").header(Caller.USER_HEADER, "x")
                .header(Caller.ROLE_HEADER, "admin")).andExpect(status().isUnauthorized());
    }

    @Test
    void takesTheIdentityFromTheTokenAndNotFromTheHeaders() throws Exception {
        mvc.perform(get("/v1/exams").header("Authorization", "Bearer student").header("x-tenant-id", "south")
                .header(Caller.USER_HEADER, "someone").header(Caller.ROLE_HEADER, "admin")).andExpect(status().isOk());
        ArgumentCaptor<Caller> caller = ArgumentCaptor.forClass(Caller.class);
        verify(exams).list(caller.capture());
        assertThat(caller.getValue()).isEqualTo(new Caller("north", "student-id", "student"));
    }

    @Test
    void everyWayToReadAnIdentityHeaderGivesTheToken() throws Exception {
        String seen = mvc.perform(get("/v1/exams/seen").header("Authorization", "Bearer student").header(Caller.TENANT_HEADER, "south", "west")
                .header("X-Other", "kept")).andReturn().getResponse().getContentAsString();
        assertThat(seen).isEqualTo("[north] [kept]");
    }

    @Test
    void checksTheRoleOfEveryArea() throws Exception {
        expect("student", get("/v1/reviews"), 403);
        expect("student", get("/v1/policies/search?q=x"), 403);
        expect("student", put("/v1/attempts/a/marks"), 403);
        expect("student", post("/v1/exams"), 403);
        expect("instructor", get("/v1/reviews"), 403);
        expect("instructor", post("/v1/exams/e/attempts"), 403);
        expect("instructor", get("/v1/attempts/a"), 403);
        expect("instructor", get("/actuator/env"), 403);
        expect("reviewer", post("/v1/exams"), 403);
        expect("reviewer", get("/v1/reviews"), 200);
        expect("no-role", get("/v1/exams"), 403);
        expect("no-tenant", get("/v1/exams"), 400);
    }

    @Test
    void aRefusedRoleGetsTheUsualAnswer() throws Exception {
        mvc.perform(get("/v1/reviews").header("Authorization", "Bearer student")).andExpect(status().isForbidden())
                .andExpect(content().contentType("application/json"))
                .andExpect(jsonPath("$.error.code").value("FORBIDDEN"))
                .andExpect(jsonPath("$.error.message").value("your role may not do this"))
                .andExpect(jsonPath("$.timestamp").isString());
    }

    @Test
    void aRoleInAnotherSpellingGetsTheStudentsView() throws Exception {
        token("spelled", Map.of("tenant_id", "north", "role", "Student"));
        ExamDraft draft = new ExamDraft("T", null, 10, 1, false, List.of(new ExamDocument.Question("q", "?", "multiple_choice",
                List.of("A", "B"), 1, "B", null)), List.of(), false, false, null, null);
        when(exams.get(any(), any())).thenReturn(new ExamDocument("e", "north", draft, Instant.EPOCH));
        String seen = mvc.perform(get("/v1/exams/e").header("Authorization", "Bearer spelled")).andReturn().getResponse().getContentAsString();
        assertThat(seen).contains("exam_id").doesNotContain("correct_option");
    }

    @Test
    void probesNeedNoToken() throws Exception {
        int code = mvc.perform(get("/actuator/health/liveness")).andReturn().getResponse().getStatus();
        assertThat(code).as("past security; the endpoint itself isn't part of this test").isEqualTo(404);
    }

    private void expect(String token, MockHttpServletRequestBuilder request, int code) throws Exception {
        mvc.perform(request.header("Authorization", "Bearer " + token)).andExpect(status().is(code));
    }

    @RestController
    static class Seen {
        @GetMapping("/v1/exams/seen")
        String headers(@RequestHeader(Caller.TENANT_HEADER) List<String> tenant, @RequestHeader("X-Other") List<String> other) {
            return tenant + " " + other;
        }
    }

    private void token(String value, Map<String, Object> claims) {
        doReturn(Jwt.withTokenValue(value).header("alg", "RS256").subject(value + "-id")
                .claims(all -> all.putAll(claims)).build()).when(decoder).decode(value);
    }
}
