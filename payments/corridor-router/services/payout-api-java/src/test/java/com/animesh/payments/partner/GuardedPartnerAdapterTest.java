// Author: Animesh Kumar Dubey
package com.animesh.payments.partner;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.animesh.payments.partner.PartnerResult.Status;
import io.github.resilience4j.bulkhead.BulkheadRegistry;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;
import java.time.Duration;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Semaphore;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Supplier;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

class GuardedPartnerAdapterTest {
    private static final PartnerResult PAID = new PartnerResult(Status.SETTLED, "R", null, 1);
    private final AtomicInteger calls = new AtomicInteger();
    private volatile Supplier<PartnerResult> behaviour = () -> PAID;
    private final GuardedPartnerAdapter guarded = new GuardedPartnerAdapter(new PartnerAdapter() {
        @Override
        public PartnerResult send(String partner, Pacs008Message message) {
            calls.incrementAndGet();
            return behaviour.get();
        }

        @Override
        public PartnerResult status(String partner, String messageId) {
            return behaviour.get();
        }

        @Override
        public PartnerResult cancel(String partner, String messageId) {
            return behaviour.get();
        }
    }, CircuitBreakerRegistry.ofDefaults(), BulkheadRegistry.ofDefaults(), new PartnerProperties(null, null, null,
            null, Duration.ofMillis(800), Duration.ofMillis(800), 1, 1, null,
            new PartnerProperties.Breaker(4, 4, Duration.ofMillis(300))));

    @AfterEach
    void close() {
        guarded.close();
    }

    @Test
    void breakerOpensPerPartnerAndRecovers() throws InterruptedException {
        behaviour = () -> PartnerResult.unknown("silent", 1);
        for (int i = 0; i < 10; i++) {
            guarded.send("a", null);
        }
        assertThat(calls).hasValue(4);
        assertThat(guarded.available("a")).isFalse();
        PartnerResult refused = guarded.send("a", null);
        assertThat(refused.status()).as("it was not sent, so another route is safe").isEqualTo(Status.SOFT_FAILED);
        assertThat(refused.reasonText()).contains("paused");
        behaviour = () -> PAID;
        assertThat(guarded.status("a", "m").settled()).as("status requests pass an open breaker").isTrue();
        assertThat(guarded.send("b", null).settled()).as("other partners are not affected").isTrue();
        Thread.sleep(400);
        assertThat(guarded.available("a")).isTrue();
        assertThat(guarded.send("a", null).settled()).isTrue();
    }

    @Test
    void aClearRefusalOfThePaymentDoesNotOpenTheBreaker() {
        behaviour = () -> new PartnerResult(Status.HARD_FAILED, null, "Account closed", 1);
        for (int i = 0; i < 10; i++) {
            guarded.send("a", null);
        }
        assertThat(calls).hasValue(10);
    }

    @Test
    void slowAndBrokenCallsAreUnknown() {
        behaviour = () -> {
            try {
                Thread.sleep(5000);
            } catch (InterruptedException stopped) {
                Thread.currentThread().interrupt();
            }
            return PAID;
        };
        assertThat(guarded.send("a", null).reasonText()).isEqualTo("No answer in 800 ms");
        behaviour = () -> {
            throw new IllegalStateException("bug");
        };
        assertThat(guarded.send("a", null).status()).isEqualTo(Status.UNKNOWN);
        assertThat(guarded.cancel("a", "m").status()).isEqualTo(Status.UNKNOWN);
    }

    @Test
    void bulkheadsKeepOnePartnerFromTakingEveryThread() throws Exception {
        Semaphore inside = new Semaphore(0);
        CountDownLatch leave = new CountDownLatch(1);
        behaviour = () -> {
            inside.release();
            try {
                leave.await();
            } catch (InterruptedException stopped) {
                Thread.currentThread().interrupt();
            }
            return PAID;
        };
        var sending = CompletableFuture.supplyAsync(() -> guarded.send("a", null));
        inside.acquire();
        PartnerResult second = guarded.send("a", null);
        assertThat(second.status()).isEqualTo(Status.SOFT_FAILED);
        assertThat(second.reasonText()).contains("busy");
        var asking = CompletableFuture.supplyAsync(() -> guarded.status("a", "m"));
        inside.acquire();
        assertThat(guarded.status("a", "m").reasonText()).isEqualTo("Too many status requests in flight");
        leave.countDown();
        assertThat(sending.get().settled()).isTrue();
        assertThat(asking.get().settled()).isTrue();
    }

    @Test
    void anInterruptedCallerLearnsThatTheResultIsUnknown() {
        Semaphore inside = new Semaphore(0);
        CountDownLatch never = new CountDownLatch(1);
        behaviour = () -> {
            inside.release();
            try {
                never.await();
            } catch (InterruptedException stopped) {
                Thread.currentThread().interrupt();
            }
            return PAID;
        };
        Thread caller = Thread.currentThread();
        Thread.ofVirtual().start(() -> {
            inside.acquireUninterruptibly();
            caller.interrupt();
        });
        PartnerResult result = guarded.send("a", null);
        assertThat(Thread.interrupted()).as("the interruption is passed on").isTrue();
        assertThat(result.status()).isEqualTo(Status.UNKNOWN);
    }

    @Test
    void defaultsFollowTheDesign() {
        PartnerProperties p = new PartnerProperties(null, null, null, null, null, null, 0, 0, java.util.List.of(), null);
        assertThat(p.sendTimeout()).isEqualTo(Duration.ofSeconds(5));
        assertThat(p.statusTimeout()).isEqualTo(Duration.ofSeconds(5));
        assertThat(p.statusChecks()).hasSize(7).startsWith(Duration.ofSeconds(5)).endsWith(Duration.ofMinutes(10));
        assertThat(p.breaker()).isEqualTo(new PartnerProperties.Breaker(20, 20, Duration.ofSeconds(30)));
        assertThatThrownBy(() -> com.animesh.payments.payout.AttemptStatus.valueOf("LOST"))
                .isInstanceOf(IllegalArgumentException.class);
    }
}
