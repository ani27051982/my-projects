// Author: Animesh Kumar Dubey
package com.animesh.payments;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.animesh.payments.events.EventPublisher;
import com.animesh.payments.events.KafkaEventPublisher;
import com.animesh.payments.events.NoopEventPublisher;
import com.animesh.payments.partner.PartnerResult;
import com.animesh.payments.payout.Attempt;
import com.animesh.payments.payout.AttemptRepository;
import com.animesh.payments.payout.Payout;
import com.animesh.payments.payout.PayoutStatus;
import com.animesh.payments.review.ReasonReviewRepository;
import com.animesh.payments.review.ReasonReviewService;
import com.animesh.payments.routing.PolicyClient.Reason;
import com.animesh.payments.webhook.WebhookDeliveryRepository;
import com.animesh.payments.webhook.WebhookProperties;
import com.animesh.payments.webhook.WebhookService;
import com.animesh.payments.webhook.WebhookService.InvalidCallbackException;
import java.math.BigDecimal;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.web.client.RestClient;
import tools.jackson.databind.json.JsonMapper;

class PlatformUnitTests {
    private static final Clock CLOCK = Clock.fixed(Instant.parse("2026-12-20T06:00:00Z"), ZoneOffset.UTC);

    private static WebhookService webhooks(List<String> hosts, boolean allowHttp) {
        WebhookProperties props = new WebhookProperties("global", Map.of("m1", "m1-secret"), hosts, allowHttp, 0,
                null, null);
        return new WebhookService(mock(WebhookDeliveryRepository.class), props, RestClient.create(),
                JsonMapper.builder().build(), CLOCK);
    }

    @Test
    void callbackUrlsAreChecked() {
        WebhookService open = webhooks(List.of(" ", "example.com"), false);
        open.validate(null);
        open.validate("https://example.com/hooks");
        open.validate("https://pay.example.com/hooks");
        assertThatThrownBy(() -> open.validate("http://example.com/x")).isInstanceOf(InvalidCallbackException.class);
        assertThatThrownBy(() -> open.validate("https://evil.com/x")).hasMessageContaining("allowed list");
        assertThatThrownBy(() -> open.validate("https://user:pw@example.com/x")).hasMessageContaining("credentials");
        assertThatThrownBy(() -> open.validate("https:///nohost")).hasMessageContaining("host");
        assertThatThrownBy(() -> open.validate("not a url")).hasMessageContaining("valid");
        assertThatThrownBy(() -> open.validate("//example.com/x")).hasMessageContaining("https");
        webhooks(List.of(), true).validate("http://anything.local/x");
    }

    @Test
    void webhookSettingsHaveDefaults() {
        WebhookProperties props = new WebhookProperties(null, null, null, false, 0, null, null);
        assertThat(props.maxAttempts()).isEqualTo(6);
        assertThat(props.initialBackoff()).isEqualTo(Duration.ofSeconds(5));
        assertThat(props.secretFor("x")).isNull();
        assertThat(WebhookService.sign("k", 1, "{}")).hasSize(64);
    }

    @Test
    void enqueueSkipsPayoutsWithoutCallback() {
        WebhookDeliveryRepository repo = mock(WebhookDeliveryRepository.class);
        WebhookService service = new WebhookService(repo, new WebhookProperties("s", null, null, true, 1,
                Duration.ofSeconds(1), Duration.ofSeconds(1)), RestClient.create(), JsonMapper.builder().build(), CLOCK);
        Payout payout = UnitTests.payout("ACC", "10");
        service.enqueue(payout);
        verify(repo, never()).save(any());
        payout.setCallbackUrl("http://127.0.0.1:1/unreachable");
        payout.finish(PayoutStatus.COMPLETED, null, CLOCK.instant());
        service.enqueue(payout);
        var saved = ArgumentCaptor.forClass(com.animesh.payments.webhook.WebhookDelivery.class);
        verify(repo).save(saved.capture());
        assertThat(saved.getValue().getPayload()).contains("COMPLETED");
        when(repo.lockDue(any(), eq(50))).thenReturn(List.of(saved.getValue()));
        assertThat(service.dispatchDue()).isEqualTo(1);
        assertThat(saved.getValue().getStatus()).isEqualTo("FAILED"); // max-attempts 1
        assertThat(saved.getValue().getNextAttemptAt()).isEqualTo(CLOCK.instant());
    }

    @SuppressWarnings("unchecked")
    @Test
    void kafkaPublisherSendsKeyedEvents() {
        KafkaTemplate<String, String> kafka = mock(KafkaTemplate.class);
        when(kafka.send(anyString(), anyString(), anyString()))
                .thenReturn(CompletableFuture.completedFuture(null))
                .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("broker down")))
                .thenThrow(new IllegalStateException("producer could not be created"));
        EventPublisher publisher = new KafkaEventPublisher(kafka, JsonMapper.builder().build(), CLOCK);
        Payout payout = UnitTests.payout("ACC", "10");
        Attempt attempt = new Attempt(payout.getId(), UUID.randomUUID(), 1, "summit-sepa",
                new PartnerResult(PartnerResult.Status.SETTLED, "REF", null, 30), null, BigDecimal.ONE,
                CLOCK.instant());
        publisher.attemptRecorded(payout, attempt, "summit-rails");
        payout.finish(PayoutStatus.COMPLETED, null, CLOCK.instant());
        publisher.payoutFinished(payout);
        ArgumentCaptor<String> body = ArgumentCaptor.forClass(String.class);
        verify(kafka).send(eq(EventPublisher.ATTEMPT_TOPIC), eq("summit-sepa"), body.capture());
        assertThat(body.getValue()).contains("\"routeId\":\"summit-sepa\"").contains("\"success\":true")
                .doesNotContain("Asha");
        publisher.payoutFinished(payout); // the third send throws and is only logged
        verify(kafka, org.mockito.Mockito.times(2)).send(eq(EventPublisher.PAYOUT_TOPIC), eq(payout.getId().toString()),
                anyString());
        NoopEventPublisher noop = new NoopEventPublisher();
        noop.attemptRecorded(payout, attempt, "p");
        noop.payoutFinished(payout);
    }

    @Test
    void reviewQueueOpensOnlyForUncertainFailures() {
        ReasonReviewRepository repo = mock(ReasonReviewRepository.class);
        ReasonReviewService service = new ReasonReviewService(repo, mock(AttemptRepository.class), CLOCK);
        Attempt failed = new Attempt(UUID.randomUUID(), UUID.randomUUID(), 1, "r",
                new PartnerResult(PartnerResult.Status.HARD_FAILED, null, "x".repeat(600), 30), "AC04",
                BigDecimal.ZERO, CLOCK.instant());
        service.openIfNeeded(failed, null);
        service.openIfNeeded(failed, new Reason("AC04", 0.9, "rules", false));
        verify(repo, never()).save(any());
        service.openIfNeeded(failed, new Reason("AC04", 0.3, "embedding", true));
        var saved = ArgumentCaptor.forClass(com.animesh.payments.review.ReasonReview.class);
        verify(repo).save(saved.capture());
        assertThat(saved.getValue().getReasonText()).hasSize(500);
        assertThat(saved.getValue().getConfidence()).isEqualByComparingTo("0.3");
        assertThat(saved.getValue().getCreatedAt()).isEqualTo(CLOCK.instant());
        Attempt settled = new Attempt(UUID.randomUUID(), UUID.randomUUID(), 1, "r",
                new PartnerResult(PartnerResult.Status.SETTLED, "REF", null, 30), null, BigDecimal.ONE,
                CLOCK.instant());
        service.openIfNeeded(settled, new Reason("AC04", 0.3, "embedding", true));
        verify(repo).save(any());
    }

    @Test
    void operatorRolesComeFromTheRealm() {
        var jwt = org.springframework.security.oauth2.jwt.Jwt.withTokenValue("t").header("alg", "none")
                .subject("sub-1").claim("realm_access", Map.of("roles", List.of("operator", 7))).build();
        assertThat(com.animesh.payments.security.SecurityTestAccess.authorities(jwt)).hasSize(1);
        assertThat(com.animesh.payments.security.SecurityTestAccess.name(jwt)).isEqualTo("sub-1");
        var bare = org.springframework.security.oauth2.jwt.Jwt.withTokenValue("t").header("alg", "none")
                .subject("s").claim("realm_access", "nope").build();
        assertThat(com.animesh.payments.security.SecurityTestAccess.authorities(bare)).isEmpty();
    }
}
