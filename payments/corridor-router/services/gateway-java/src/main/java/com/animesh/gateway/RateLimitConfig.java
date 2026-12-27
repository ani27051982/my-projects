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
import org.springframework.data.redis.connection.ReactiveRedisConnection;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.http.HttpHeaders;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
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
    KeyResolver callerKey() {
        return RateLimitConfig::callerOf;
    }

    /**
     * The API key, or who the verified token belongs to: a merchant can fetch as many tokens as it
     * likes, and they all count together. Anything else counts by the header as it came. Nobody has
     * checked the key or that header yet, so each kind has its own first word: no text that a stranger
     * sends can count in the bucket of a verified merchant.
     */
    static Mono<String> callerOf(ServerWebExchange exchange) {
        HttpHeaders headers = exchange.getRequest().getHeaders();
        String key = headers.getFirst("X-Api-Key");
        Mono<String> caller = key != null ? Mono.just("key " + key)
                : exchange.getPrincipal().ofType(JwtAuthenticationToken.class).mapNotNull(RateLimitConfig::ownerOf)
                        .defaultIfEmpty("header " + headers.getFirst(HttpHeaders.AUTHORIZATION));
        return caller.map(who -> "caller-" + hash("SHA-256", who));
    }

    private static String ownerOf(JwtAuthenticationToken token) {
        String merchant = token.getToken().getClaimAsString("merchant_id");
        String owner = merchant != null ? merchant : token.getToken().getSubject();
        return owner == null ? null : "token " + owner;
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
