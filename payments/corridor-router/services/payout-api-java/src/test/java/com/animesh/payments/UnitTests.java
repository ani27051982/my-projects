// Author: Animesh Kumar Dubey
package com.animesh.payments;

import static org.assertj.core.api.Assertions.assertThat;

import com.animesh.payments.compliance.ComplianceService;
import com.animesh.payments.config.CorridorProperties;
import com.animesh.payments.partner.Pacs008Mapper;
import com.animesh.payments.partner.Pacs008Message;
import com.animesh.payments.partner.PartnerResult;
import com.animesh.payments.partner.SimulatedPartnerAdapter;
import com.animesh.payments.payout.Payout;
import com.animesh.payments.routing.RouteCandidate;
import java.math.BigDecimal;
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
                new CorridorProperties.Policy("http://p", null, null), new CorridorProperties.Routing(0),
                new CorridorProperties.Compliance(null, null, null, null), null);
        assertThat(empty.policy().timeout()).isEqualTo(Duration.ofMillis(800));
        assertThat(empty.routing().maxAttempts()).isEqualTo(3);
        assertThat(empty.security().apiKeys()).isEmpty();
        ComplianceService service = new ComplianceService(empty);
        assertThat(service.check("INR-EUR", BigDecimal.TEN, null, "").reasons()).hasSize(1);
        assertThat(new SimulatedPartnerAdapter(empty)).isNotNull();
    }

    @Test
    void pacs008MessageCarriesEscapedFields() {
        Pacs008Message message = new Pacs008Mapper().map(payout("DE89370400440532013000", "1234.5"), 2,
                "merchant-1", NOW);
        assertThat(message.messageId()).endsWith("-2");
        assertThat(message.xml())
                .contains("urn:iso:std:iso:20022:tech:xsd:pacs.008.001.08")
                .contains("<IntrBkSttlmAmt Ccy=\"EUR\">1234.50</IntrBkSttlmAmt>")
                .contains("<Nm>Asha &lt;Rao&gt; &amp; Co</Nm>")
                .contains("<Prtry>FAMILY</Prtry>")
                .contains("<CreDtTm>2026-12-21T05:30:00Z</CreDtTm>");
        Payout noPurpose = new Payout("m", "k", "h", BigDecimal.ONE, "INR", "EUR", null, "STANDARD", "A'B\"C",
                "ACC1", NOW);
        assertThat(new Pacs008Mapper().map(noPurpose, 1, "m", NOW).xml())
                .contains("<Prtry>OTHER</Prtry>").contains("A&apos;B&quot;C");
    }

    @Test
    void simulatedPartnersAreDeterministicAndHonourTestAccounts() {
        SimulatedPartnerAdapter adapter = new SimulatedPartnerAdapter(TestFixtures.properties());
        Pacs008Mapper mapper = new Pacs008Mapper();
        Pacs008Message normal = mapper.map(payout("ACC-1", "500"), 1, "m", NOW);
        assertThat(adapter.send("atlas-bank", normal)).isEqualTo(adapter.send("atlas-bank", normal));
        assertThat(adapter.send("atlas-bank", mapper.map(payout("TEST-CLOSED-1", "5"), 1, "m", NOW)).status())
                .isEqualTo(PartnerResult.Status.HARD_FAILED);
        Payout soft = payout("TEST-SOFT-FIRST-9", "5");
        assertThat(adapter.send("atlas-bank", mapper.map(soft, 1, "m", NOW)).status())
                .isEqualTo(PartnerResult.Status.SOFT_FAILED);
        int settled = 0;
        int soft2 = 0;
        int hard = 0;
        for (int i = 0; i < 400; i++) {
            Payout p = payout("ACC-" + i, "20000");
            PartnerResult r = adapter.send(i % 2 == 0 ? "harbor-fx" : "unknown-partner", mapper.map(p, 1, "m", NOW));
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
}
