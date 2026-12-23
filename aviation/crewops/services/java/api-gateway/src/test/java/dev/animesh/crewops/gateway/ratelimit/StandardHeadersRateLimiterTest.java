// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway.ratelimit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;

import java.util.Map;

import org.junit.jupiter.api.Test;
import org.springframework.cloud.gateway.filter.ratelimit.RateLimiter.Response;
import org.springframework.cloud.gateway.filter.ratelimit.RedisRateLimiter;
import org.springframework.cloud.gateway.support.ConfigurationService;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.data.redis.core.script.RedisScript;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;

/** How a token-bucket answer becomes the IETF RateLimit headers, and when it is passed on untouched. */
class StandardHeadersRateLimiterTest {

    private final SimpleMeterRegistry meters = new SimpleMeterRegistry();

    @SuppressWarnings("unchecked")
    private StandardHeadersRateLimiter limiter() {
        StandardHeadersRateLimiter limiter = new StandardHeadersRateLimiter(mock(ReactiveStringRedisTemplate.class),
                mock(RedisScript.class), mock(ConfigurationService.class), meters);
        limiter.getConfig().put("crew-ops-api",
                new RedisRateLimiter.Config().setReplenishRate(20).setBurstCapacity(40).setRequestedTokens(1));
        return limiter;
    }

    private static Response answer(boolean allowed, String remaining) {
        return new Response(allowed, Map.of(RedisRateLimiter.REMAINING_HEADER, remaining));
    }

    @Test
    void anAllowedRequestGetsPolicyAndRemainingTokens() {
        Response out = limiter().withStandardHeaders("crew-ops-api", answer(true, "37"));

        assertThat(out.isAllowed()).isTrue();
        assertThat(out.getHeaders())
                .containsEntry(StandardHeadersRateLimiter.POLICY_HEADER, "\"crew-ops-api\";q=40;w=2")
                .containsEntry(StandardHeadersRateLimiter.LIMIT_HEADER, "\"crew-ops-api\";r=37;t=1")
                .containsEntry(RedisRateLimiter.REMAINING_HEADER, "37")
                .doesNotContainKey("Retry-After");
    }

    @Test
    void aLimitedRequestAlsoGetsRetryAfter() {
        Response out = limiter().withStandardHeaders("crew-ops-api", answer(false, "0"));

        assertThat(out.isAllowed()).isFalse();
        assertThat(out.getHeaders())
                .containsEntry(StandardHeadersRateLimiter.LIMIT_HEADER, "\"crew-ops-api\";r=0;t=2")
                .containsEntry("Retry-After", "1");
    }

    @Test
    void anUnknownRouteOrAnAnswerWithoutRemainingIsPassedOnUntouched() {
        StandardHeadersRateLimiter limiter = limiter();
        Response unknownRoute = answer(true, "5");
        Response noRemaining = new Response(true, Map.of());

        assertThat(limiter.withStandardHeaders("forecast", unknownRoute)).isSameAs(unknownRoute);
        assertThat(limiter.withStandardHeaders("crew-ops-api", noRemaining)).isSameAs(noRemaining);
        assertThat(meters.find("crewops.gateway.ratelimit.failopen").counters()).isEmpty();
    }

    @Test
    void redisDownIsLetThroughWithoutHeadersAndCounted() {
        Response failOpen = answer(true, "-1");

        Response out = limiter().withStandardHeaders("crew-ops-api", failOpen);

        assertThat(out).isSameAs(failOpen);
        assertThat(out.getHeaders()).doesNotContainKey(StandardHeadersRateLimiter.LIMIT_HEADER);
        assertThat(meters.get("crewops.gateway.ratelimit.failopen").tag("route", "crew-ops-api").counter().count())
                .isEqualTo(1);
    }
}
