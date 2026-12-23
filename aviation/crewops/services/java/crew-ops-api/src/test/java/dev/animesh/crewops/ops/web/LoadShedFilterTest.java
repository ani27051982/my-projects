// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.web;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Duration;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

import jakarta.servlet.ServletRequest;
import jakarta.servlet.ServletResponse;

import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockFilterChain;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;

import dev.animesh.crewops.ops.config.OpsProperties.LoadShed;
import dev.animesh.crewops.ops.web.LoadShedFilter.Priority;

class LoadShedFilterTest {

    private final SimpleMeterRegistry meters = new SimpleMeterRegistry();

    private static MockHttpServletRequest request(String method, String path) {
        MockHttpServletRequest r = new MockHttpServletRequest(method, path);
        r.setRequestURI(path);
        return r;
    }

    @Test
    void decisionsAreCriticalWritesNormalReadsLowAndTheStreamExempt() {
        assertThat(LoadShedFilter.classify(request("POST", "/api/v1/scenarios/sc-1/approve"))).isEqualTo(Priority.CRITICAL);
        assertThat(LoadShedFilter.classify(request("POST", "/api/v1/scenarios/sc-1/reject"))).isEqualTo(Priority.CRITICAL);
        assertThat(LoadShedFilter.classify(request("POST", "/api/v1/scenarios/sc-1/resolve"))).isEqualTo(Priority.CRITICAL);
        assertThat(LoadShedFilter.classify(request("POST", "/api/v1/change-requests/cr-1/approve"))).isEqualTo(Priority.CRITICAL);
        assertThat(LoadShedFilter.classify(request("POST", "/api/v1/scenarios"))).isEqualTo(Priority.NORMAL);
        assertThat(LoadShedFilter.classify(request("POST", "/api/v1/change-requests"))).isEqualTo(Priority.NORMAL);
        assertThat(LoadShedFilter.classify(request("GET", "/api/v1/risks"))).isEqualTo(Priority.LOW);
        assertThat(LoadShedFilter.classify(request("HEAD", "/api/v1/scenarios"))).isEqualTo(Priority.LOW);
        assertThat(LoadShedFilter.classify(request("OPTIONS", "/api/v1/scenarios"))).isEqualTo(Priority.LOW);
        assertThat(LoadShedFilter.classify(request("GET", "/api/v1/stream"))).isEqualTo(Priority.EXEMPT);
        assertThat(LoadShedFilter.classify(request("GET", "/actuator/health/readiness"))).isEqualTo(Priority.EXEMPT);
    }

    @Test
    void underLoadReadsAreShedFirstAndDecisionsNever() throws Exception {
        LoadShedFilter filter = new LoadShedFilter(new LoadShed(true, 2, 3, Duration.ofSeconds(3)), meters);
        CountDownLatch release = new CountDownLatch(1);
        CountDownLatch entered = new CountDownLatch(3);
        ExecutorService pool = Executors.newVirtualThreadPerTaskExecutor();
        MockFilterChain blocking = new MockFilterChain() {
            @Override
            public void doFilter(ServletRequest req, ServletResponse res) {
                entered.countDown();
                try {
                    release.await(10, TimeUnit.SECONDS);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
            }
        };
        // Three slow requests are running: two reads and one write.
        Future<?> a = pool.submit(() -> run(filter, request("GET", "/api/v1/risks"), blocking));
        awaitInFlight(filter, 1);
        Future<?> b = pool.submit(() -> run(filter, request("GET", "/api/v1/scenarios"), blocking));
        awaitInFlight(filter, 2);
        Future<?> c = pool.submit(() -> run(filter, request("POST", "/api/v1/scenarios"), blocking));
        assertThat(entered.await(5, TimeUnit.SECONDS)).isTrue();
        assertThat(filter.inFlight()).isEqualTo(3);

        MockHttpServletResponse read = run(filter, request("GET", "/api/v1/risks"), new MockFilterChain());
        assertThat(read.getStatus()).isEqualTo(503);
        assertThat(read.getHeader("Retry-After")).isEqualTo("3");
        assertThat(read.getHeader("RateLimit")).isEqualTo("\"reads\";r=0;t=3");
        assertThat(read.getContentAsString()).contains("\"priority\":\"LOW\"");

        MockHttpServletResponse write = run(filter, request("POST", "/api/v1/change-requests"), new MockFilterChain());
        assertThat(write.getStatus()).isEqualTo(503);

        for (String decision : new String[] {"/api/v1/scenarios/sc-1/approve", "/api/v1/scenarios/sc-1/reject",
                "/api/v1/change-requests/cr-1/approve"}) {
            MockHttpServletResponse critical = run(filter, request("POST", decision), new MockFilterChain());
            assertThat(critical.getStatus()).as(decision).isEqualTo(200);
            assertThat(critical.getHeader("Retry-After")).isNull();
        }
        // Exempt paths are not counted and never shed.
        assertThat(run(filter, request("GET", "/actuator/health"), new MockFilterChain()).getStatus()).isEqualTo(200);

        release.countDown();
        a.get(5, TimeUnit.SECONDS);
        b.get(5, TimeUnit.SECONDS);
        c.get(5, TimeUnit.SECONDS);
        assertThat(filter.inFlight()).isZero();
        assertThat(meters.get("crewops.loadshed.shed").tag("priority", "low").counter().count()).isEqualTo(1);
        assertThat(meters.get("crewops.loadshed.shed").tag("priority", "normal").counter().count()).isEqualTo(1);

        // Load gone: reads pass again and carry the draft-12 headers.
        MockHttpServletResponse calm = run(filter, request("GET", "/api/v1/risks"), new MockFilterChain());
        assertThat(calm.getStatus()).isEqualTo(200);
        assertThat(calm.getHeader("RateLimit-Policy")).isEqualTo("\"reads\";q=2;qu=\"concurrent-requests\"");
        assertThat(calm.getHeader("RateLimit")).isEqualTo("\"reads\";r=1");
        pool.close();
    }

    @Test
    void switchedOffItCountsNothing() throws Exception {
        LoadShedFilter filter = new LoadShedFilter(new LoadShed(false, 0, 0, Duration.ofSeconds(1)), meters);
        assertThat(run(filter, request("GET", "/api/v1/risks"), new MockFilterChain()).getStatus()).isEqualTo(200);
        filter.limits(0, 0);
        assertThat(run(filter, request("POST", "/api/v1/scenarios"), new MockFilterChain()).getStatus()).isEqualTo(200);
    }

    private static void awaitInFlight(LoadShedFilter filter, int n) throws InterruptedException {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(5);
        while (filter.inFlight() < n && System.nanoTime() < deadline) {
            Thread.sleep(10);
        }
    }

    private static MockHttpServletResponse run(LoadShedFilter filter, MockHttpServletRequest request,
                                               MockFilterChain chain) {
        MockHttpServletResponse response = new MockHttpServletResponse();
        try {
            filter.doFilter(request, response, chain);
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
        return response;
    }
}
