// Author: Animesh Kumar Dubey
package com.animesh.payments.outbox;

import java.time.Duration;

/** Sends outbox events to one kind of destination. */
public interface ChannelSender {
    OutboxEvent.Channel channel();

    /** Sends one event and returns normally only when the other side has taken it. */
    void send(OutboxEvent event) throws Exception;

    /** How long to wait after the first failure; every later wait is twice as long. */
    Duration firstWait();

    /** Tries before giving up, or 0 to keep trying for ever. */
    int maxAttempts();

    /** Thrown when the event was not sent because its receiver is paused or busy. */
    class PostponedException extends RuntimeException {
        private final transient Duration wait;

        public PostponedException(String why, Duration wait) {
            super(why);
            this.wait = wait;
        }

        public Duration getWait() {
            return wait;
        }
    }
}
