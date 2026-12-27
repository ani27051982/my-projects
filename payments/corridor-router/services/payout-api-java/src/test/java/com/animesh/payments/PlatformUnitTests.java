// Author: Animesh Kumar Dubey
package com.animesh.payments;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;

import com.animesh.payments.partner.PartnerResult;
import com.animesh.payments.payout.Attempt;
import com.animesh.payments.payout.AttemptRepository;
import com.animesh.payments.review.ReasonReviewRepository;
import com.animesh.payments.review.ReasonReviewService;
import com.animesh.payments.routing.PolicyClient.Reason;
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
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

class PlatformUnitTests {
    private static final Clock CLOCK = Clock.fixed(Instant.parse("2026-12-20T06:00:00Z"), ZoneOffset.UTC);

    private static WebhookService webhooks(List<String> hosts, boolean allowHttp) {
        WebhookProperties props = new WebhookProperties("global", Map.of("m1", "m1-secret"), hosts, allowHttp, 0,
                null, null, 0, null);
        return new WebhookService(props);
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
        WebhookService anyHost = webhooks(List.of(), false);
        anyHost.validate("https://merchant.example/hooks");
        for (String inside : List.of("localhost", "127.0.0.1", "10.1.2.3", "192.168.1.1", "172.20.0.1",
                "169.254.169.254", "0.0.0.0", "[::1]", "100.64.0.1", "2130706433")) {
            assertThatThrownBy(() -> anyHost.validate("https://" + inside + "/x"))
                    .hasMessageContaining("public address");
        }
    }

    @Test
    void webhookSettingsHaveDefaults() {
        WebhookProperties props = new WebhookProperties(null, null, null, false, 0, null, null, 0, null);
        assertThat(props.maxAttempts()).isEqualTo(6);
        assertThat(props.initialBackoff()).isEqualTo(Duration.ofSeconds(5));
        assertThat(props.maxConcurrentPerHost()).isEqualTo(5);
        assertThat(props.pauseFor()).isEqualTo(Duration.ofMinutes(1));
        assertThat(props.secretFor("x")).isNull();
        assertThatThrownBy(() -> WebhookService.sign("", 1, "{}")).isInstanceOf(IllegalArgumentException.class);
        assertThat(WebhookService.sign("k", 1, "{}")).hasSize(64);
    }

    @Test
    void reviewQueueOpensOnlyForUncertainFailures() {
        ReasonReviewRepository repo = mock(ReasonReviewRepository.class);
        ReasonReviewService service = new ReasonReviewService(repo, mock(AttemptRepository.class), CLOCK);
        Attempt failed = new Attempt(UUID.randomUUID(), UUID.randomUUID(), 1, "r", "m-1", CLOCK.instant());
        failed.apply(new PartnerResult(PartnerResult.Status.HARD_FAILED, null, "x".repeat(600), 30), "AC04",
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
        Attempt settled = new Attempt(UUID.randomUUID(), UUID.randomUUID(), 1, "r", "m-2", CLOCK.instant());
        settled.apply(new PartnerResult(PartnerResult.Status.SETTLED, "REF", null, 30), null, BigDecimal.ONE,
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
        var named = org.springframework.security.oauth2.jwt.Jwt.withTokenValue("t").header("alg", "none")
                .subject("s").claim("preferred_username", "anna").claim("realm_access", Map.of("roles", "x")).build();
        assertThat(com.animesh.payments.security.SecurityTestAccess.authorities(named)).isEmpty();
        assertThat(com.animesh.payments.security.SecurityTestAccess.name(named)).isEqualTo("anna");
    }
}
