// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.service;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.Collection;
import java.util.Comparator;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.function.Function;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Component;

import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.guard.DutyPeriod;
import dev.animesh.crewops.common.rules.RuleSet;
import dev.animesh.crewops.common.util.Ttl;
import dev.animesh.crewops.roster.config.RosterProperties;
import dev.animesh.crewops.roster.domain.CrewNotFoundException;
import dev.animesh.crewops.roster.domain.DutyTotalsView;
import dev.animesh.crewops.roster.repo.RosterRepository;

/**
 * Rolling FDP over 168 h and flight time over 672 h per crew. Written through to Redis key
 * crew:duty:{crewId} (TTL 24 h plus up to 10% jitter) and rebuilt from PostgreSQL on a miss.
 */
@Component
public class DutyTotals {

    private static final Logger log = LoggerFactory.getLogger(DutyTotals.class);
    static final String KEY_PREFIX = "crew:duty:";

    private final RosterRepository repo;
    private final DutyBuilder dutyBuilder;
    private final RuleSetProvider rules;
    private final StringRedisTemplate redis;
    private final RosterProperties props;
    private final Clock clock;

    public DutyTotals(RosterRepository repo, DutyBuilder dutyBuilder, RuleSetProvider rules,
                      StringRedisTemplate redis, RosterProperties props, Clock clock) {
        this.repo = repo;
        this.dutyBuilder = dutyBuilder;
        this.rules = rules;
        this.redis = redis;
        this.props = props;
        this.clock = clock;
    }

    /** Redis first; on a miss (or unreadable value) rebuild from PostgreSQL and write back. */
    public DutyTotalsView get(String crewId) {
        Optional<DutyTotalsView> cached = Optional.ofNullable(redis.opsForValue().get(KEY_PREFIX + crewId))
                .flatMap(this::parse);
        return cached.orElseGet(() -> refresh(crewId));
    }

    public DutyTotalsView refresh(String crewId) {
        DutyTotalsView view = compute(crewId);
        redis.opsForValue().set(KEY_PREFIX + crewId, EventJson.write(view), Ttl.withJitter(props.dutyTtl()));
        return view;
    }

    /** Best effort after a commit: a Redis outage must not fail an applied change. */
    public void refreshQuietly(Collection<String> crewIds) {
        for (String crew : crewIds) {
            try {
                refresh(crew);
            } catch (RuntimeException e) {
                log.warn("could not refresh duty totals for {}; next read rebuilds them", crew, e);
            }
        }
    }

    public DutyTotalsView compute(String crewId) {
        if (!repo.crewExists(crewId)) {
            throw new CrewNotFoundException(crewId);
        }
        Instant asOf = props.asOf() != null ? props.asOf() : clock.instant();
        OffsetDateTime end = asOf.atOffset(ZoneOffset.UTC);
        LocalDate day = end.toLocalDate();
        Set<String> pairings = repo.currentPairings(List.of(crewId)).get(crewId);
        Map<String, LocalDate> dates = repo.serviceDates(pairings);
        List<String> recent = pairings.stream()
                .filter(p -> !dates.get(p).isBefore(day.minusDays(30)) && !dates.get(p).isAfter(day.plusDays(1)))
                .toList();
        RuleSet rs = rules.guard().rules();
        List<DutyPeriod> started = dutyBuilder.duties(recent, DutyBuilder.Overlay.NONE).stream()
                .filter(d -> !d.report(rs).isAfter(end))
                .toList();
        double fdp = hoursWithin(started, end.minusHours(168), rs, d -> d.fdp(rs));
        double flown = hoursWithin(started, end.minusHours(672), rs, DutyPeriod::flightTime);
        OffsetDateTime lastRelease = started.stream().map(d -> d.release(rs))
                .max(Comparator.naturalOrder()).orElse(null);
        return new DutyTotalsView(crewId, fdp, flown, lastRelease, repo.currentVersion());
    }

    private static double hoursWithin(List<DutyPeriod> duties, OffsetDateTime from, RuleSet rs,
                                      Function<DutyPeriod, Duration> measure) {
        long seconds = duties.stream().filter(d -> !d.report(rs).isBefore(from))
                .map(measure).mapToLong(Duration::toSeconds).sum();
        return seconds / 3600.0;
    }

    private Optional<DutyTotalsView> parse(String json) {
        try {
            return Optional.of(EventJson.read(json, DutyTotalsView.class));
        } catch (RuntimeException e) {
            log.warn("unreadable crew:duty value; rebuilding", e);
            return Optional.empty();
        }
    }
}
