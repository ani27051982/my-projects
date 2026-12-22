// Author: Animesh Kumar Dubey
package com.animesh.exam.support;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.animesh.exam.domain.ApiExceptions.Conflict;
import com.mongodb.MongoException;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.dao.DuplicateKeyException;

class TransactionRetryTest {
    private final TransactionRetry retry = new TransactionRetry();
    private final AtomicInteger calls = new AtomicInteger();

    @AfterEach
    void clearInterrupt() { Thread.interrupted(); }

    @Test
    void runsAnAbortedTransactionAgain() {
        String result = retry.execute(() -> {
            if (calls.incrementAndGet() < 3) throw aborted();
            return "done";
        });
        assertThat(result).isEqualTo("done");
        assertThat(calls).hasValue(3);
    }

    @Test
    void givesUpWithAConflict() {
        assertThatThrownBy(() -> retry.execute(() -> fail(new DuplicateKeyException("taken")))).isInstanceOf(Conflict.class);
        assertThat(calls).hasValue(TransactionRetry.MAX_ATTEMPTS);
    }

    @Test
    void leavesOtherErrorsAlone() {
        assertThatThrownBy(() -> retry.execute(() -> fail(new IllegalStateException(new MongoException("other")))))
                .isInstanceOf(IllegalStateException.class);
        assertThat(calls).hasValue(1);
    }

    @Test
    void stopsWhenTheServiceShutsDown() {
        Thread.currentThread().interrupt();
        assertThatThrownBy(() -> retry.execute(() -> fail(aborted()))).isInstanceOf(Conflict.class);
        assertThat(calls).hasValue(1);
    }

    private Object fail(RuntimeException error) {
        calls.incrementAndGet();
        throw error;
    }

    /** MongoDB's error as it arrives, wrapped by Spring. */
    private static RuntimeException aborted() {
        MongoException error = new MongoException("write conflict");
        error.addLabel(MongoException.TRANSIENT_TRANSACTION_ERROR_LABEL);
        return new RuntimeException(error);
    }
}
