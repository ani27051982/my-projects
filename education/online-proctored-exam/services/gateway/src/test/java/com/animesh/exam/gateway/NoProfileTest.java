// Author: Animesh Kumar Dubey
package com.animesh.exam.gateway;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.Test;

/** Forgetting to set a profile must not open the API. */
class NoProfileTest extends GatewayRunning {
    @Test
    void refusesEveryCallToTheApi() throws Exception {
        assertThat(call("GET", "/api/v1/exams", null, "X-Tenant-ID", "t", "X-User-ID", "u", "X-User-Role", "admin").statusCode()).isEqualTo(401);
        assertThat(call("GET", "/", null).body()).isEqualTo("the web app");
        assertThat(SEEN).isEmpty();
    }
}
