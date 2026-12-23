// Author: Animesh Kumar Dubey
package com.animesh.exam.config;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.animesh.exam.api.ExamController;
import com.animesh.exam.domain.AccommodationService;
import com.animesh.exam.domain.ExamService;
import com.animesh.exam.support.Caller;
import com.animesh.exam.support.TransactionRetry;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.webmvc.test.autoconfigure.WebMvcTest;
import org.springframework.context.annotation.Import;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

/** Forgetting to set a profile must not open the service. */
@WebMvcTest(ExamController.class)
@Import({SimpleMeterRegistry.class, ClockConfiguration.class})
class NoProfileTest {
    @Autowired MockMvc mvc;
    @MockitoBean ExamService exams;
    @MockitoBean AccommodationService accommodations;
    @MockitoBean TransactionRetry retry;

    @Test
    void refusesTheIdentityHeaders() throws Exception {
        mvc.perform(get("/v1/exams").header(Caller.TENANT_HEADER, "t").header(Caller.USER_HEADER, "u")
                .header(Caller.ROLE_HEADER, "admin")).andExpect(status().isUnauthorized());
    }
}
