// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import java.time.Clock;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import tools.jackson.databind.JsonNode;

import dev.animesh.crewops.common.audit.CanonicalJson;
import dev.animesh.crewops.common.audit.HashChain;
import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.ops.domain.AuditEntry;
import dev.animesh.crewops.ops.domain.ChainStatus;
import dev.animesh.crewops.ops.repo.AuditRepository;

/**
 * Append-only, hash-chained audit log. Each row's hash is SHA-256 of the previous row's hash
 * followed by the canonical JSON of {at, actor, action, subject, detail}; the first prev_hash is 64
 * zeros. Changing any stored field breaks every later link, which {@link #verify()} detects.
 */
@Service
public class AuditLog {

    private final AuditRepository repo;
    private final Clock clock;

    public AuditLog(AuditRepository repo, Clock clock) {
        this.repo = repo;
        this.clock = clock;
    }

    @Transactional
    public void append(String actor, String action, String subject, Map<String, ?> detail) {
        repo.lockChain();
        String prev = repo.lastHash().orElse(HashChain.GENESIS);
        Instant at = clock.instant().truncatedTo(ChronoUnit.MICROS);
        JsonNode detailNode = detail == null ? null : EventJson.mapper().valueToTree(detail);
        String hash = HashChain.next(prev, canonical(at, actor, action, subject, detailNode));
        repo.insert(at, actor, action, subject, detailNode == null ? null : EventJson.write(detailNode), prev, hash);
    }

    @Transactional(readOnly = true)
    public List<AuditEntry> latest(int limit, String subject) {
        return repo.latest(limit, subject);
    }

    @Transactional(readOnly = true)
    public ChainStatus verify() {
        AtomicReference<String> expectedPrev = new AtomicReference<>(HashChain.GENESIS);
        AtomicLong rows = new AtomicLong();
        AtomicReference<Long> broken = new AtomicReference<>();
        repo.forEach(e -> {
            rows.incrementAndGet();
            if (broken.get() != null) {
                return;
            }
            String recomputed = HashChain.next(e.prevHash(), canonical(e.at(), e.actor(), e.action(), e.subject(), e.detail()));
            if (!e.prevHash().equals(expectedPrev.get()) || !recomputed.equals(e.hash())) {
                broken.set(e.id());
            }
            expectedPrev.set(e.hash());
        });
        return new ChainStatus(broken.get() == null, rows.get(), broken.get());
    }

    static String canonical(Instant at, String actor, String action, String subject, JsonNode detail) {
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("at", at.toString());
        row.put("actor", actor);
        row.put("action", action);
        row.put("subject", subject);
        row.put("detail", detail);
        return CanonicalJson.write(row);
    }
}
