// Author: Animesh Kumar Dubey
package com.animesh.payments.partner;

import com.animesh.payments.config.CorridorProperties;
import com.animesh.payments.partner.PartnerResult.Status;
import java.math.BigDecimal;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.SplittableRandom;

/**
 * Stands in for real partners inside the process, for local runs and tests. Each partner has a base
 * success rate; large amounts hurt some of them, the same shape as the Python simulator. Results are
 * deterministic for a given message, so tests and demos repeat exactly.
 *
 * <p>Test accounts, all acting on the first attempt only except the first one:
 * <ul>
 * <li>TEST-CLOSED: always refused, the account is closed.</li>
 * <li>TEST-SOFT-FIRST: the partner is unavailable.</li>
 * <li>TEST-SILENT: no answer, but the money was paid; the second status request says so.</li>
 * <li>TEST-LOST: no answer, and the partner never received the message.</li>
 * <li>TEST-HELD: no answer, and none to any status request either.</li>
 * </ul>
 */
public class SimulatedPartnerAdapter implements PartnerAdapter {
    private static final Map<String, Double> BASE_SUCCESS = Map.of(
            "atlas-bank", 0.93, "harbor-fx", 0.90, "summit-rails", 0.95,
            "meridian-pay", 0.91, "orbit-wallet", 0.88);
    private static final BigDecimal LARGE = new BigDecimal("5000");
    private static final int REMEMBERED = 10_000;
    private final long seed;
    private final Map<String, Entry> ledger = new LinkedHashMap<>() {
        @Override
        protected boolean removeEldestEntry(Map.Entry<String, Entry> eldest) {
            return size() > REMEMBERED;
        }
    };

    /** What this partner knows about one message, and how many status requests it ignores first. */
    private static final class Entry {
        private PartnerResult result;
        private int silentFor;

        Entry(PartnerResult result, int silentFor) {
            this.result = result;
            this.silentFor = silentFor;
        }
    }

    public SimulatedPartnerAdapter(CorridorProperties properties) {
        this.seed = properties.simulation() == null ? 42 : properties.simulation().seed();
    }

    @Override
    public synchronized PartnerResult send(String partner, Pacs008Message message) {
        String key = partner + "/" + message.messageId();
        Entry known = ledger.get(key);
        if (known != null) {
            return known.result; // the same message id is the same payment
        }
        SplittableRandom random = new SplittableRandom(seed ^ message.messageId().hashCode());
        long latency = 150 + random.nextLong(900);
        String account = message.creditorAccount();
        boolean first = message.messageId().endsWith("-1");
        if (first && account.startsWith("TEST-LOST")) {
            return PartnerResult.unknown("No answer from the partner", latency);
        }
        if (first && (account.startsWith("TEST-SILENT") || account.startsWith("TEST-HELD"))) {
            ledger.put(key, new Entry(paid(partner, random, latency),
                    account.startsWith("TEST-HELD") ? Integer.MAX_VALUE : 1));
            return PartnerResult.unknown("No answer from the partner", latency);
        }
        PartnerResult result = decide(partner, message, account, first, random, latency);
        ledger.put(key, new Entry(result, 0));
        return result;
    }

    @Override
    public synchronized PartnerResult status(String partner, String messageId) {
        Entry entry = ledger.get(partner + "/" + messageId);
        if (entry == null) {
            return new PartnerResult(Status.NOT_FOUND, null, "The partner never received this payment", 20);
        }
        if (entry.silentFor > 0) {
            entry.silentFor--;
            return PartnerResult.unknown("No answer to the status request", 20);
        }
        return entry.result;
    }

    @Override
    public synchronized PartnerResult cancel(String partner, String messageId) {
        String key = partner + "/" + messageId;
        Entry entry = ledger.get(key);
        if (entry == null) {
            PartnerResult refused = new PartnerResult(Status.SOFT_FAILED, null,
                    "Cancelled before it was received", 20);
            ledger.put(key, new Entry(refused, 0));
            return refused;
        }
        return entry.silentFor > 0 ? PartnerResult.unknown("No answer to the cancel request", 20) : entry.result;
    }

    private static PartnerResult paid(String partner, SplittableRandom random, long latency) {
        return new PartnerResult(Status.SETTLED, partner.toUpperCase() + "-" + Long.toHexString(random.nextLong()),
                null, latency);
    }

    private static PartnerResult decide(String partner, Pacs008Message message, String account, boolean first,
            SplittableRandom random, long latency) {
        if (account.startsWith("TEST-CLOSED")) {
            return new PartnerResult(Status.HARD_FAILED, null, "Beneficiary account closed", latency);
        }
        if (first && account.startsWith("TEST-SOFT-FIRST")) {
            return new PartnerResult(Status.SOFT_FAILED, null, "Correspondent unavailable, try later", latency);
        }
        double success = BASE_SUCCESS.getOrDefault(partner, 0.85);
        if (message.amount().compareTo(LARGE) > 0
                && ("harbor-fx".equals(partner) || "orbit-wallet".equals(partner))) {
            success -= 0.3;
        }
        if (random.nextDouble() < success) {
            return paid(partner, random, latency);
        }
        return random.nextDouble() < 0.7
                ? new PartnerResult(Status.SOFT_FAILED, null, "Scheme unavailable, try later", latency)
                : new PartnerResult(Status.HARD_FAILED, null, "Account number does not exist", latency);
    }
}
