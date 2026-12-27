// Author: Animesh Kumar Dubey
package com.animesh.payments;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.animesh.payments.compliance.ComplianceService;
import com.animesh.payments.config.CorridorProperties;
import com.animesh.payments.partner.Pacs008Mapper;
import com.animesh.payments.partner.Pacs008Message;
import com.animesh.payments.partner.PartnerResult;
import com.animesh.payments.partner.SimulatedPartnerAdapter;
import com.animesh.payments.payout.Payout;
import com.animesh.payments.routing.RouteCandidate;
import com.animesh.payments.api.PayoutRequestAccess;
import com.animesh.payments.payout.HeldPayoutService;
import com.animesh.payments.payout.HeldResolution;
import com.animesh.payments.payout.HeldResolutionRepository;
import com.animesh.payments.payout.PayoutRepository;
import com.animesh.payments.payout.PayoutStatus;
import com.animesh.payments.routing.RouteEntity;
import com.animesh.payments.saga.SagaRunner;
import java.math.BigDecimal;
import java.time.Clock;
import java.time.ZoneOffset;
import java.util.Optional;
import org.springframework.dao.DataIntegrityViolationException;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;

class UnitTests {
    private static final Instant NOW = Instant.parse("2026-12-21T05:30:00Z");

    static Payout payout(String account, String amount) {
        return new Payout("merchant-1", "idem-0001", "hash", new BigDecimal(amount), "INR", "EUR", "FAMILY",
                "STANDARD", "Asha <Rao> & Co", account, NOW);
    }

    @Test
    void complianceChecksCorridorLimitPurposeAndSanctions() {
        ComplianceService service = new ComplianceService(TestFixtures.properties());
        assertThat(service.check("INR-EUR", new BigDecimal("500"), "FAMILY", "Asha Rao").allowed()).isTrue();
        assertThat(service.check("INR-JPY", new BigDecimal("500"), "FAMILY", "Asha Rao").reasons())
                .containsExactly("Corridor INR-JPY is not supported");
        assertThat(service.check("INR-EUR", new BigDecimal("300000"), "FAMILY", "Asha Rao").reasons())
                .containsExactly("Amount is above the INR-EUR limit of 250000");
        assertThat(service.check("INR-EUR", new BigDecimal("50000"), null, "Asha Rao").reasons())
                .containsExactly("A purpose code is required above 10000");
        assertThat(service.check("INR-EUR", new BigDecimal("50"), null, "Asha Rao").allowed()).isTrue();
        assertThat(service.check("INR-EUR", new BigDecimal("50"), "BRIBE", "Asha Rao").reasons())
                .containsExactly("Unknown purpose code BRIBE");
        assertThat(service.check("INR-EUR", new BigDecimal("50"), "FAMILY", "person, BLOCKED test")
                .reasons()).containsExactly("Beneficiary matches a sanctions list entry");
        assertThat(service.check("INR-EUR", new BigDecimal("50"), "FAMILY", "Blöcked Tëst Person").allowed())
                .isFalse();
        assertThat(service.check("INR-EUR", new BigDecimal("50"), "FAMILY", "Test Person").allowed()).isTrue();
    }

    @Test
    void complianceWorksWithEmptyConfiguration() {
        CorridorProperties empty = new CorridorProperties(new CorridorProperties.Security(null),
                new CorridorProperties.Policy("http://p", null, null, 0, null), new CorridorProperties.Routing(0),
                new CorridorProperties.Compliance(null, null, null, null), null, null, null);
        assertThat(empty.policy().timeout()).isEqualTo(Duration.ofMillis(800));
        assertThat(empty.routing().maxAttempts()).isEqualTo(3);
        assertThat(empty.security().apiKeys()).isEmpty();
        assertThat(empty.policy().clientRegistration()).isEmpty();
        assertThat(empty.events().enabled()).isFalse();
        assertThat(empty.saga().answerWithin()).isEqualTo(Duration.ofSeconds(3));
        ComplianceService service = new ComplianceService(empty);
        assertThat(service.check("INR-EUR", BigDecimal.TEN, null, "").reasons()).hasSize(1);
        assertThat(new SimulatedPartnerAdapter(empty)).isNotNull();
    }

    @Test
    void pacs008MessageCarriesEscapedFields() {
        Pacs008Message message = new Pacs008Mapper().map(payout("DE89370400440532013000", "1234.5"), 2, NOW);
        assertThat(message.messageId()).endsWith("-2").hasSize(34); // ISO 20022 allows 35
        assertThat(message.endToEndId()).hasSize(32);
        assertThat(message.xml())
                .contains("urn:iso:std:iso:20022:tech:xsd:pacs.008.001.08")
                .contains("<IntrBkSttlmAmt Ccy=\"EUR\">1234.50</IntrBkSttlmAmt>")
                .contains("<Nm>Asha &lt;Rao&gt; &amp; Co</Nm>")
                .contains("<Prtry>FAMILY</Prtry>")
                .contains("<CreDtTm>2026-12-21T05:30:00Z</CreDtTm>");
        Payout noPurpose = new Payout("m", "k", "h", BigDecimal.ONE, "INR", "EUR", null, "STANDARD", "A'B\"C",
                "ACC1", NOW);
        assertThat(new Pacs008Mapper().map(noPurpose, 1, NOW).xml())
                .contains("<Prtry>OTHER</Prtry>").contains("A&apos;B&quot;C");
    }

    @Test
    void simulatedPartnersAreDeterministicAndHonourTestAccounts() {
        SimulatedPartnerAdapter adapter = new SimulatedPartnerAdapter(TestFixtures.properties());
        Pacs008Mapper mapper = new Pacs008Mapper();
        Pacs008Message normal = mapper.map(payout("ACC-1", "500"), 1, NOW);
        assertThat(adapter.send("atlas-bank", normal)).isEqualTo(adapter.send("atlas-bank", normal));
        assertThat(adapter.send("atlas-bank", mapper.map(payout("TEST-CLOSED-1", "5"), 1, NOW)).status())
                .isEqualTo(PartnerResult.Status.HARD_FAILED);
        Payout soft = payout("TEST-SOFT-FIRST-9", "5");
        assertThat(adapter.send("atlas-bank", mapper.map(soft, 1, NOW)).status())
                .isEqualTo(PartnerResult.Status.SOFT_FAILED);
        int settled = 0;
        int soft2 = 0;
        int hard = 0;
        for (int i = 0; i < 400; i++) {
            Payout p = payout("ACC-" + i, "20000");
            PartnerResult r = adapter.send(i % 2 == 0 ? "harbor-fx" : "unknown-partner", mapper.map(p, 1, NOW));
            switch (r.status()) {
                case SETTLED -> settled++;
                case SOFT_FAILED -> soft2++;
                default -> hard++;
            }
            assertThat(r.latencyMs()).isBetween(150L, 1050L);
        }
        assertThat(settled).isGreaterThan(200);
        assertThat(soft2).isPositive();
        assertThat(hard).isPositive();
    }

    @Test
    void quotedCostIncludesFixedFee() {
        RouteCandidate route = new RouteCandidate("r", "p", "SWIFT_GPI", 30, 12, 30);
        assertThat(route.quotedCostBps(1000)).isEqualTo(150.0);
        assertThat(route.quotedCostBps(0)).isEqualTo(120030.0);
    }

    @Test
    void propertiesKeepGivenValues() {
        CorridorProperties p = TestFixtures.properties();
        assertThat(p.compliance().purposes()).isEqualTo(Set.of("FAMILY", "TRADE", "OTHER"));
        assertThat(p.compliance().sanctionedNames()).isEqualTo(List.of("Blocked Test Person"));
        assertThat(p.security().apiKeys()).isEqualTo(Map.of("key-1", "merchant-1"));
        assertThat(p.simulation().seed()).isEqualTo(42);
    }

    private static org.springframework.boot.context.properties.bind.Binder defaults() throws java.io.IOException {
        var defaults = new org.springframework.core.env.StandardEnvironment();
        new org.springframework.boot.env.YamlPropertySourceLoader().load("defaults",
                new org.springframework.core.io.ClassPathResource("application.yml"))
                .forEach(defaults.getPropertySources()::addLast);
        return org.springframework.boot.context.properties.bind.Binder.get(defaults);
    }

    @Test
    void theDefaultsAcceptNoApiKey() throws Exception {
        CorridorProperties bound = defaults().bind("corridor", CorridorProperties.class).get();
        assertThat(bound.security().apiKeys()).isEmpty();
    }

    /** A secret that everybody can read here would let everybody sign. */
    @Test
    void theDefaultsHoldNoWebhookSecret() throws Exception {
        var webhooks = defaults().bind("corridor.webhooks",
                com.animesh.payments.webhook.WebhookProperties.class).get();
        assertThat(webhooks.secretFor("merchant-1")).isNullOrEmpty();
    }

    @Test
    void complianceIgnoresLimitsThatAreNotSet() {
        CorridorProperties noPurposeRule = new CorridorProperties(null, null, null,
                new CorridorProperties.Compliance(List.of(), Map.of("INR-EUR", BigDecimal.TEN), null, null), null, null,
                null);
        ComplianceService service = new ComplianceService(noPurposeRule);
        assertThat(service.check("INR-EUR", BigDecimal.ONE, null, null).allowed()).isTrue();
    }

    @Test
    void simulatedPartnersRememberWhatTheyWereSent() {
        SimulatedPartnerAdapter adapter = new SimulatedPartnerAdapter(TestFixtures.properties());
        Pacs008Mapper mapper = new Pacs008Mapper();
        Pacs008Message held = mapper.map(payout("TEST-HELD-1", "5"), 1, NOW);
        assertThat(adapter.send("orbit-wallet", held).conclusive()).isFalse();
        assertThat(adapter.status("orbit-wallet", held.messageId()).conclusive()).isFalse();
        assertThat(adapter.cancel("orbit-wallet", held.messageId()).conclusive()).isFalse();
        Pacs008Message second = mapper.map(payout("TEST-HELD-1", "20000"), 2, NOW);
        PartnerResult answer = adapter.send("orbit-wallet", second);
        assertThat(answer.conclusive()).as("test accounts act on the first attempt only").isTrue();
        assertThat(adapter.cancel("orbit-wallet", second.messageId())).as("too late to cancel").isEqualTo(answer);
        Pacs008Message lost = mapper.map(payout("TEST-LOST-1", "5"), 1, NOW);
        adapter.send("atlas-bank", lost);
        assertThat(adapter.status("atlas-bank", lost.messageId()).status()).isEqualTo(PartnerResult.Status.NOT_FOUND);
        adapter.cancel("atlas-bank", lost.messageId());
        assertThat(adapter.send("atlas-bank", lost).status()).as("a late arrival is refused")
                .isEqualTo(PartnerResult.Status.SOFT_FAILED);
        for (int i = 0; i < 10_050; i++) {
            adapter.cancel("atlas-bank", "m-" + i);
        }
        assertThat(adapter.status("atlas-bank", "m-0").status()).as("the oldest are forgotten")
                .isEqualTo(PartnerResult.Status.NOT_FOUND);
        for (String partner : List.of("harbor-fx", "summit-rails")) {
            assertThat(adapter.send(partner, mapper.map(payout("ACC-9", "20000"), 1, NOW)).conclusive()).isTrue();
        }
        assertThat(adapter.send("harbor-fx", mapper.map(payout("TEST-SOFT-FIRST-1", "5"), 2, NOW)).reasonText())
                .isNotEqualTo("Correspondent unavailable, try later");
    }

    @Test
    void routesServeOnlyTheirCorridorsAndAmounts() {
        RouteEntity off = new RouteEntity("r", "p", "WALLET", "INR-EUR", BigDecimal.ONE, BigDecimal.ONE,
                BigDecimal.ONE, BigDecimal.TEN, false);
        assertThat(off.serves("INR-EUR", BigDecimal.ONE)).isFalse();
    }

    @Test
    void aBlankCallbackMeansNone() {
        assertThat(PayoutRequestAccess.callback(" ")).isNull();
        assertThat(PayoutRequestAccess.callback(null)).isNull();
        assertThat(PayoutRequestAccess.callback(" https://x.example/h ")).isEqualTo("https://x.example/h");
        assertThat(PayoutRequestAccess.tier("GOLD")).isEqualTo("GOLD");
        assertThat(PayoutRequestAccess.tier(null)).isEqualTo("STANDARD");
    }

    @Test
    void theApplicationStartsWithSpring() {
        try (var spring = org.mockito.Mockito.mockStatic(org.springframework.boot.SpringApplication.class)) {
            PayoutApiApplication.main(new String[] {"--x"});
            spring.verify(() -> org.springframework.boot.SpringApplication.run(PayoutApiApplication.class, "--x"));
        }
        assertThat(new PayoutApiApplication()).isNotNull();
    }

    /** Two operators, or two requests with one key, can meet between the look and the insert. */
    @Test
    void theLoserOfARaceGetsTheWinnersResult() {
        HeldResolutionRepository resolutions = mock(HeldResolutionRepository.class);
        PayoutRepository payouts = mock(PayoutRepository.class);
        Payout payout = payout("ACC", "5");
        payout.moveTo(PayoutStatus.HELD, null, NOW);
        when(payouts.findById(any())).thenReturn(Optional.of(payout));
        HeldResolution winner = new HeldResolution(payout.getId(), "SETTLED", "r", null, "first", NOW);
        when(resolutions.findById(any())).thenReturn(Optional.empty(), Optional.of(winner));
        when(resolutions.saveAndFlush(any())).thenThrow(new DataIntegrityViolationException("taken"));
        HeldPayoutService held = new HeldPayoutService(payouts, resolutions, mock(SagaRunner.class),
                Clock.fixed(NOW, ZoneOffset.UTC));
        assertThat(held.resolve(payout.getId(), "SETTLED", "r", null, "second").getResolvedBy()).isEqualTo("first");
    }
}
