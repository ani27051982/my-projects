// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import com.animesh.exam.support.TransactionRetry;
import java.util.List;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/** Closes attempts whose time is over, including those of students who shut the browser. */
@Component
public class AttemptExpiryJob {
    static final int BATCH_SIZE = 200;
    private static final Logger log = LoggerFactory.getLogger(AttemptExpiryJob.class);
    private final AttemptService attempts;
    private final TransactionRetry retry;

    public AttemptExpiryJob(AttemptService attempts, TransactionRetry retry) {
        this.attempts = attempts;
        this.retry = retry;
    }

    @Scheduled(fixedDelayString = "${exam.attempt.expiry-poll-delay:5000}")
    public void closeExpiredAttempts() {
        List<AttemptDocument> expired = attempts.findExpired(BATCH_SIZE);
        for (AttemptDocument attempt : expired) {
            try {
                retry.execute(() -> attempts.closeExpired(attempt.getId(), attempt.getTenantId()));
            } catch (RuntimeException error) {
                // One attempt must not hold up the rest; the next run tries it again.
                log.warn("could not close expired attempt attemptId={} errorType={}", attempt.getId(),
                        error.getClass().getSimpleName());
            }
        }
    }
}
