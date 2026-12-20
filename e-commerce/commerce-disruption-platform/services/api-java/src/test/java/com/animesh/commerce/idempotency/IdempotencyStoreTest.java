// Author: Animesh Kumar Dubey
package com.animesh.commerce.idempotency;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.time.Duration;
import java.util.Optional;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.data.redis.RedisConnectionFailureException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;

class IdempotencyStoreTest {
    private ValueOperations<String, String> values;
    private IdempotencyStore store;

    @BeforeEach
    @SuppressWarnings("unchecked")
    void setUp() {
        StringRedisTemplate redis = mock(StringRedisTemplate.class);
        values = mock(ValueOperations.class);
        when(redis.opsForValue()).thenReturn(values);
        store = new IdempotencyStore(redis, Duration.ofHours(24));
    }

    @Test
    void remembersAndFindsCasesPerTenantAndKey() {
        when(values.get("idem:case:tenant-a:key-1")).thenReturn("case-1");
        assertEquals(Optional.of("case-1"), store.find("tenant-a", "key-1"));
        store.remember("tenant-a", "key-1", "case-1");
        verify(values).setIfAbsent("idem:case:tenant-a:key-1", "case-1", Duration.ofHours(24));
    }

    @Test
    void redisOutageFallsBackWithoutFailingTheRequest() {
        when(values.get("idem:case:tenant-a:key-1")).thenThrow(new RedisConnectionFailureException("down"));
        when(values.setIfAbsent("idem:case:tenant-a:key-1", "case-1", Duration.ofHours(24)))
                .thenThrow(new RedisConnectionFailureException("down"));
        assertTrue(store.find("tenant-a", "key-1").isEmpty());
        store.remember("tenant-a", "key-1", "case-1");
    }
}
