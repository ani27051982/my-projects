// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway.config;

import java.net.InetSocketAddress;
import java.security.Principal;
import java.util.List;

import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.cloud.gateway.filter.ratelimit.RedisRateLimiter;
import org.springframework.cloud.gateway.support.ConfigurationService;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.cloud.gateway.filter.ratelimit.KeyResolver;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.web.server.ServerWebExchange;

import io.micrometer.core.instrument.MeterRegistry;
import reactor.core.publisher.Mono;

import dev.animesh.crewops.gateway.ratelimit.StandardHeadersRateLimiter;

/**
 * Rate-limit buckets are per person: the JWT subject when the request carries a valid token, the
 * client IP otherwise. The per-route rates are in application.yml (RequestRateLimiter filters).
 */
@Configuration(proxyBeanMethods = false)
public class RateLimitConfig {

    /** Replaces the auto-configured limiter (same bean name) with the one that adds the standard headers. */
    @Bean
    StandardHeadersRateLimiter redisRateLimiter(ReactiveStringRedisTemplate redis,
                                                @Qualifier(RedisRateLimiter.REDIS_SCRIPT_NAME) RedisScript<List<Long>> script,
                                                ConfigurationService configuration, MeterRegistry meters) {
        return new StandardHeadersRateLimiter(redis, script, configuration, meters);
    }

    @Bean
    KeyResolver principalOrIpKeyResolver() {
        return exchange -> exchange.getPrincipal()
                .map(Principal::getName)
                .filter(name -> !name.isBlank())
                .map(name -> "sub:" + name)
                .switchIfEmpty(Mono.fromSupplier(() -> "ip:" + clientIp(exchange)));
    }

    static String clientIp(ServerWebExchange exchange) {
        InetSocketAddress remote = exchange.getRequest().getRemoteAddress();
        if (remote == null) {
            return "unknown";
        }
        return remote.getAddress() != null ? remote.getAddress().getHostAddress() : remote.getHostString();
    }
}
