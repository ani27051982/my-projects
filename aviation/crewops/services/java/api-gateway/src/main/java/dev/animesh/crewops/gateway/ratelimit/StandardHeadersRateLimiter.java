// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway.ratelimit;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.cloud.gateway.filter.ratelimit.RedisRateLimiter;
import org.springframework.cloud.gateway.support.ConfigurationService;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.http.HttpHeaders;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import reactor.core.publisher.Mono;

/**
 * Spring Cloud Gateway's Redis token bucket, plus:
 * <ul>
 *   <li>the IETF RateLimit headers (draft-ietf-httpapi-ratelimit-headers-12):
 *       {@code RateLimit-Policy: "crew-ops-api";q=40;w=2} (quota = burst, window = seconds to refill
 *       it) and {@code RateLimit: "crew-ops-api";r=37;t=1} (tokens left, seconds until full); a 429
 *       also gets {@code Retry-After}. The older X-RateLimit-* headers are still sent.</li>
 *   <li><b>Fail-open with a metric.</b> When Redis cannot be reached the request is let through (the
 *       gateway's built-in behaviour) and {@code crewops_gateway_ratelimit_failopen_total{route}} counts
 *       it, so an alert can fire. Failing closed would turn a cache outage into a full outage of the
 *       console while every service still checks the token and roles itself and the services shed
 *       their own load; a short window without per-user limits is the smaller risk. No RateLimit
 *       headers are sent then, as the state is unknown.</li>
 * </ul>
 */
public class StandardHeadersRateLimiter extends RedisRateLimiter {

    public static final String POLICY_HEADER = "RateLimit-Policy";
    public static final String LIMIT_HEADER = "RateLimit";
    private static final Logger log = LoggerFactory.getLogger(StandardHeadersRateLimiter.class);

    private final MeterRegistry meters;

    public StandardHeadersRateLimiter(ReactiveStringRedisTemplate redis, RedisScript<List<Long>> script,
                                      ConfigurationService configuration, MeterRegistry meters) {
        super(redis, script, configuration);
        this.meters = meters;
    }

    @Override
    public Mono<Response> isAllowed(String routeId, String id) {
        return super.isAllowed(routeId, id).map(response -> withStandardHeaders(routeId, response));
    }

    Response withStandardHeaders(String routeId, Response response) {
        Config config = getConfig().get(routeId);
        String remainingValue = response.getHeaders().get(REMAINING_HEADER);
        if (config == null || remainingValue == null) {
            return response;
        }
        long remaining = Long.parseLong(remainingValue);
        if (remaining < 0) {
            Counter.builder("crewops.gateway.ratelimit.failopen").tag("route", routeId)
                    .description("requests let through because the rate limiter's Redis was unavailable")
                    .register(meters).increment();
            log.warn("rate limiter store unavailable on route {}; request let through (fail-open)", routeId);
            return response;
        }
        int replenish = Math.max(1, config.getReplenishRate());
        long burst = config.getBurstCapacity();
        Map<String, String> headers = new LinkedHashMap<>(response.getHeaders());
        headers.put(POLICY_HEADER, "\"%s\";q=%d;w=%d".formatted(routeId, burst, ceilDiv(burst, replenish)));
        headers.put(LIMIT_HEADER, "\"%s\";r=%d;t=%d".formatted(routeId, remaining,
                ceilDiv(Math.max(0, burst - remaining), replenish)));
        if (!response.isAllowed()) {
            headers.put(HttpHeaders.RETRY_AFTER, Long.toString(Math.max(1, ceilDiv(config.getRequestedTokens(), replenish))));
        }
        return new Response(response.isAllowed(), headers);
    }

    private static long ceilDiv(long a, long b) {
        return (a + b - 1) / b;
    }
}
