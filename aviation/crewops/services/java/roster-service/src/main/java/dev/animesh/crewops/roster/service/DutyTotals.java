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
import org.springframework.dao.DataAccessException;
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
 * Rolling FDP over 168 h and flight time over 672 h per crew, up to now; of a duty that is only partly
 * inside a window, the part inside counts. Written through to Redis key crew:duty:{crewId} (TTL 24 h
 * plus up to 10% jitter) and rebuilt from PostgreSQL on a miss or while Redis is away.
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
        try {
            Optional<DutyTotalsView> cached = Optional.ofNullable(redis.opsForValue().get(KEY_PREFIX + crewId))
                    .flatMap(this::parse);
            if (cached.isPresent()) {
                return cached.get();
            }
        } catch (DataAccessException e) {
            log.warn("Redis unavailable; duty totals for {} come from PostgreSQL: {}", crewId, e.getMessage());
            return compute(crewId);
        }
        return refresh(crewId);
    }

    public DutyTotalsView refresh(String crewId) {
        DutyTotalsView view = compute(crewId);
        try {
            redis.opsForValue().set(KEY_PREFIX + crewId, EventJson.write(view), Ttl.withJitter(props.dutyTtl()));
        } catch (DataAccessException e) {
            log.warn("Redis unavailable; duty totals for {} not cached: {}", crewId, e.getMessage());
        }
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
        double fdp = hours(started, d -> d.fdpWithin(rs, end.minusHours(168), end));
        double flown = hours(started, d -> d.flightTimeWithin(end.minusHours(672), end));
        OffsetDateTime lastRelease = started.stream().map(d -> d.release(rs))
                .max(Comparator.naturalOrder()).orElse(null);
        return new DutyTotalsView(crewId, fdp, flown, lastRelease, repo.currentVersion());
    }

    private static double hours(List<DutyPeriod> duties, Function<DutyPeriod, Duration> measure) {
        return duties.stream().map(measure).mapToLong(Duration::toSeconds).sum() / 3600.0;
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
