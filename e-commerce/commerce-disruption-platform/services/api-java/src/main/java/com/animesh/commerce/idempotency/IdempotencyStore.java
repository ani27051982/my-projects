// Author: Animesh Kumar Dubey
package com.animesh.commerce.idempotency;

import java.time.Duration;
import java.util.Optional;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.DataAccessException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Component;

/**
 * Fast first check for repeated requests. Redis remembers which case an Idempotency-Key created;
 * the database's unique key stays the source of truth, so a Redis outage never creates duplicates.
 */
@Component
public class IdempotencyStore {
    private static final Logger LOG = LoggerFactory.getLogger(IdempotencyStore.class);
    private final StringRedisTemplate redis;
    private final Duration ttl;

    public IdempotencyStore(StringRedisTemplate redis,
                            @Value("${commerce.idempotency.ttl:PT24H}") Duration ttl) {
        this.redis = redis;
        this.ttl = ttl;
    }

    public Optional<String> find(String tenantId, String key) {
        try {
            return Optional.ofNullable(redis.opsForValue().get(redisKey(tenantId, key)));
        } catch (DataAccessException error) {
            LOG.warn("Idempotency cache unavailable; falling back to the database");
            return Optional.empty();
        }
    }

    public void remember(String tenantId, String key, String caseId) {
        try {
            redis.opsForValue().setIfAbsent(redisKey(tenantId, key), caseId, ttl);
        } catch (DataAccessException error) {
            LOG.warn("Idempotency cache unavailable; the database key still prevents duplicates");
        }
    }

    static String redisKey(String tenantId, String key) {
        return "idem:case:" + tenantId + ":" + key;
    }
}
