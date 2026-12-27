// Author: Animesh Kumar Dubey
package com.animesh.exam.gateway;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.ArrayList;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.test.context.ActiveProfiles;

/** On your own computer: demo users named by headers, and no sign-in. */
@ActiveProfiles("local")
class LocalGatewayTest extends GatewayRunning {
    @Test
    void demoUsersPassAndAreCountedOneByOne() throws Exception {
        List<Integer> codes = new ArrayList<>();
        for (int sent = 0; sent < 12; sent++) {
            codes.add(call("POST", "/api/v1/attempts/a/proctor/windows", "{}", "X-Tenant-ID", "t", "X-User-ID", "s1").statusCode());
        }
        assertThat(codes).contains(200, 429);
        assertThat(call("POST", "/api/v1/attempts/a/proctor/windows", "{}", "X-Tenant-ID", "t", "X-User-ID", "s2").statusCode()).isEqualTo(200);
        assertThat(SEEN).last().asString().contains("user=s2");
    }

    /** Otherwise somebody who has just come waits behind the requests of everybody who is there already. */
    @Test
    void aThreadOfItsOwnTakesNewConnections() throws Exception {
        assertThat(call("GET", "/", "").statusCode()).isEqualTo(200);
        assertThat(Thread.getAllStackTraces().keySet()).extracting(Thread::getName).anyMatch(name -> name.startsWith("accept-select"));
    }
}
