// Author: Animesh Kumar Dubey
package com.animesh.gateway;

import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.util.HexFormat;
import java.util.concurrent.atomic.AtomicInteger;
import org.springframework.cloud.gateway.filter.ratelimit.KeyResolver;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Primary;
import org.springframework.data.redis.connection.ReactiveRedisConnection;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.http.HttpHeaders;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

/**
 * Who a rate limit counts for. The limits themselves are in application.yml and the counters are in
 * Redis, shared by all gateway replicas. While Redis is down requests pass, and an alert fires.
 */
@Configuration
public class RateLimitConfig {
    private static final Duration PING_LIMIT = Duration.ofSeconds(1);
    private final AtomicInteger up = new AtomicInteger(1);
    private final ReactiveStringRedisTemplate redis;

    public RateLimitConfig(ReactiveStringRedisTemplate redis, MeterRegistry meters) {
        this.redis = redis;
        Gauge.builder("gateway.rate.limiter.up", up, AtomicInteger::get)
                .description("1 while the shared rate limit counters can be reached").register(meters);
    }

    /** One bucket per caller. The key is a hash, so no API key or token is ever written to Redis. */
    @Bean
    @Primary
    KeyResolver callerKey() {
        return exchange -> Mono.just(callerOf(exchange));
    }

    /** One bucket per address, which stops a caller who tries out keys. */
    @Bean
    KeyResolver addressKey() {
        return exchange -> Mono.just("address-" + addressOf(exchange.getRequest().getRemoteAddress()));
    }

    static String callerOf(ServerWebExchange exchange) {
        HttpHeaders headers = exchange.getRequest().getHeaders();
        String key = headers.getFirst("X-Api-Key");
        return "caller-" + hash("SHA-256", key != null ? key : String.valueOf(headers.getFirst(HttpHeaders.AUTHORIZATION)));
    }

    static String addressOf(InetSocketAddress address) {
        return address == null ? "unknown" : address.getHostString();
    }

    static String hash(String algorithm, String value) {
        try {
            return HexFormat.of().formatHex(
                    MessageDigest.getInstance(algorithm).digest(value.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException error) {
            throw new IllegalStateException(error);
        }
    }

    @Scheduled(fixedDelayString = "${gateway.limiter-check:PT5S}")
    void checkRedis() {
        up.set(Boolean.TRUE.equals(redis.execute(ReactiveRedisConnection::ping).next().map(pong -> true)
                .timeout(PING_LIMIT).onErrorReturn(false).block()) ? 1 : 0);
    }
}
