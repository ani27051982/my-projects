// Author: Animesh Kumar Dubey
package com.animesh.exam.support;

import com.animesh.exam.domain.ApiExceptions.Conflict;
import com.mongodb.MongoException;
import java.util.concurrent.ThreadLocalRandom;
import java.util.function.Supplier;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Component;

/**
 * Runs a transaction again when MongoDB aborts it because another one touched the same document.
 * It must wrap the transactional call from outside: an aborted transaction cannot be continued.
 */
@Component
public class TransactionRetry {
    static final int MAX_ATTEMPTS = 5;

    public <T> T execute(Supplier<T> transaction) {
        for (int attempt = 1; ; attempt++) {
            try {
                return transaction.get();
            } catch (RuntimeException error) {
                if (!isRetryable(error)) throw error;
                if (attempt == MAX_ATTEMPTS) {
                    throw new Conflict("another change was saved at the same moment; try again");
                }
                pause(attempt);
            }
        }
    }

    static boolean isRetryable(Throwable error) {
        // The unique indexes settle races between two starts: on the next try the loser reads the winner.
        if (error instanceof DuplicateKeyException) return true;
        for (Throwable cause = error; cause != null; cause = cause.getCause()) {
            if (cause instanceof MongoException mongo
                    && mongo.hasErrorLabel(MongoException.TRANSIENT_TRANSACTION_ERROR_LABEL)) {
                return true;
            }
        }
        return false;
    }

    private static void pause(int attempt) {
        try {
            Thread.sleep(ThreadLocalRandom.current().nextLong(5L << attempt) + 5);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw new Conflict("request was interrupted; try again");
        }
    }
}
