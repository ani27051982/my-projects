// Author: Animesh Kumar Dubey
package com.animesh.payments.webhook;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/** Delivers due webhooks every few seconds. Off in tests, which call dispatchDue() directly. */
@Component
@EnableScheduling
@ConditionalOnProperty(name = "corridor.webhooks.scheduler-enabled", havingValue = "true", matchIfMissing = true)
public class WebhookScheduler {
    private final WebhookService webhooks;

    public WebhookScheduler(WebhookService webhooks) {
        this.webhooks = webhooks;
    }

    @Scheduled(fixedDelayString = "${corridor.webhooks.poll-interval:PT2S}")
    public void dispatch() {
        webhooks.dispatchDue();
    }
}
