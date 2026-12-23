// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.service;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

import com.github.benmanes.caffeine.cache.Cache;
import com.github.benmanes.caffeine.cache.Caffeine;

import dev.animesh.crewops.common.guard.LegalityGuard;
import dev.animesh.crewops.common.rules.RuleSetParser;
import dev.animesh.crewops.roster.repo.RosterRepository;

/**
 * Supplies the guard compiled from the active rule set. The compiled guard is kept in an in-process
 * Caffeine cache and evicted when rules.changed.v1 activates another version. With no active row in
 * roster.duty_rule_set the bundled copy of rules/part117.json is used.
 */
@Component
public class RuleSetProvider {

    private static final Logger log = LoggerFactory.getLogger(RuleSetProvider.class);
    private static final String ACTIVE = "active";

    private final RosterRepository repo;
    private final Cache<String, LegalityGuard> cache = Caffeine.newBuilder().maximumSize(1).build();

    public RuleSetProvider(RosterRepository repo) {
        this.repo = repo;
    }

    public LegalityGuard guard() {
        return cache.get(ACTIVE, k -> new LegalityGuard(repo.activeRuleSetBody()
                .map(RuleSetParser::parse)
                .orElseGet(RuleSetParser::bundledDefault)));
    }

    /** Activates a stored version; returns false (and keeps the current rules) when it is not stored. */
    @Transactional
    public boolean activate(String ruleSetId, int version) {
        if (!repo.activateRuleSet(ruleSetId, version)) {
            log.warn("rules.changed.v1 names {}:{} which is not in roster.duty_rule_set; keeping current rules",
                    ruleSetId, version);
            return false;
        }
        evict();
        log.info("activated rule set {}:{}", ruleSetId, version);
        return true;
    }

    public void evict() {
        cache.invalidateAll();
    }
}
