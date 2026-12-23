// Author: Animesh Kumar Dubey
package com.animesh.payments.api;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import org.hamcrest.Matchers;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.CannotCreateTransactionException;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

class ApiExceptionHandlerTest {
    @RestController
    static class Broken {
        @GetMapping("/database")
        String database() {
            throw new CannotCreateTransactionException("password=secret");
        }

        @GetMapping("/bug")
        String bug() {
            throw new UnsupportedOperationException("internal detail");
        }
    }

    private final MockMvc mvc = MockMvcBuilders.standaloneSetup(new Broken())
            .setControllerAdvice(new ApiExceptionHandler()).build();

    @Test
    void withoutTheDatabaseTheCallerIsToldToRepeat() throws Exception {
        mvc.perform(get("/database")).andExpect(status().isServiceUnavailable())
                .andExpect(header().string("Retry-After", "10"))
                .andExpect(jsonPath("$.detail", Matchers.containsString("same Idempotency-Key")))
                .andExpect(content().string(Matchers.not(Matchers.containsString("secret"))));
    }

    @Test
    void aBugShowsNoDetails() throws Exception {
        mvc.perform(get("/bug")).andExpect(status().isInternalServerError())
                .andExpect(content().string(Matchers.not(Matchers.containsString("internal detail"))));
    }
}
