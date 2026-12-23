// Author: Animesh Kumar Dubey
package com.animesh.exam.gateway;

/** Fills steadily up to its size; every request takes one token. Time comes in as nanoseconds. */
final class TokenBucket {
    private static final double NANOS = 1e9;
    private final double perSecond;
    private final int size;
    private double tokens;
    private long filledAt;

    TokenBucket(LimitSettings.Limit limit, long now) {
        perSecond = limit.perSecond();
        size = limit.burst();
        tokens = size;
        filledAt = now;
    }

    /** 0 when a token was taken, otherwise the whole seconds until there is one again. */
    synchronized int take(long now) {
        tokens = Math.min(size, tokens + (now - filledAt) / NANOS * perSecond);
        filledAt = now;
        if (tokens >= 1) {
            tokens--;
            return 0;
        }
        return (int) Math.ceil((1 - tokens) / perSecond);
    }
}
