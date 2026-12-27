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
import dev.animesh.crewops.roster.repo.RosterRepository.RuleSetKey;

/**
 * Supplies the guard compiled from the active rule set. Which version is active is read from
 * roster.duty_rule_set for every check, so all replicas switch together when rules.changed.v1 reaches
 * one of them; only the compiled guard of a version is cached (Caffeine). With no active row the bundled
 * copy of rules/part117.json is used.
 */
@Component
public class RuleSetProvider {

    private static final Logger log = LoggerFactory.getLogger(RuleSetProvider.class);
    private static final RuleSetKey BUNDLED = new RuleSetKey("bundled", 0);

    private final RosterRepository repo;
    private final Cache<RuleSetKey, LegalityGuard> cache = Caffeine.newBuilder().maximumSize(1).build();

    public RuleSetProvider(RosterRepository repo) {
        this.repo = repo;
    }

    public LegalityGuard guard() {
        return cache.get(repo.activeRuleSet().orElse(BUNDLED), key -> new LegalityGuard(
                key == BUNDLED ? RuleSetParser.bundledDefault() : RuleSetParser.parse(repo.ruleSetBody(key))));
    }

    /** Activates a stored version; returns false (and keeps the current rules) when it is not stored. */
    @Transactional
    public boolean activate(String ruleSetId, int version) {
        if (!repo.activateRuleSet(ruleSetId, version)) {
            log.warn("rules.changed.v1 names {}:{} which is not in roster.duty_rule_set; keeping current rules",
                    ruleSetId, version);
            return false;
        }
        log.info("activated rule set {}:{}", ruleSetId, version);
        return true;
    }
}
