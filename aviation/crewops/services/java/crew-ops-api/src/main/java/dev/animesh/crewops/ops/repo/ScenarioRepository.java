// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.repo;

import java.sql.Array;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.Arrays;
import java.util.List;
import java.util.Optional;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

import tools.jackson.core.type.TypeReference;

import dev.animesh.crewops.common.events.Change;
import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.RecoveryOption;
import dev.animesh.crewops.ops.domain.OptionView;
import dev.animesh.crewops.ops.domain.Scenario;
import dev.animesh.crewops.ops.domain.ScenarioStatus;

/** ops.scenario and ops.recovery_option. */
@Repository
public class ScenarioRepository {

    private static final TypeReference<List<Change>> CHANGES = new TypeReference<>() {
    };

    private final JdbcClient jdbc;

    public ScenarioRepository(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    /** Serialises concurrent attempts to open a scenario for the same cluster. */
    public void lockCluster(String clusterId) {
        jdbc.sql("SELECT pg_advisory_xact_lock(hashtext(?))").param("cluster:" + clusterId).query((rs, n) -> 1).list();
    }

    public void insert(Scenario s) {
        jdbc.sql("""
                        INSERT INTO ops.scenario (scenario_id, cluster_id, risk_ids, crew_ids, status, deadline,
                                                  created_at, updated_at, version)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""")
                .params(s.scenarioId(), s.clusterId(), s.riskIds().toArray(String[]::new),
                        s.crewIds().toArray(String[]::new), s.status().name(), Timestamp.from(s.deadline()),
                        Timestamp.from(s.createdAt()), Timestamp.from(s.updatedAt()), s.rosterVersion())
                .update();
    }

    public Optional<Scenario> find(String scenarioId) {
        return jdbc.sql("SELECT * FROM ops.scenario WHERE scenario_id = ?").param(scenarioId)
                .query(ScenarioRepository::scenario).optional();
    }

    /** Locks the scenario row until the transaction ends, so two decisions on it run one after the other. */
    public Optional<Scenario> findForUpdate(String scenarioId) {
        return jdbc.sql("SELECT * FROM ops.scenario WHERE scenario_id = ? FOR UPDATE").param(scenarioId)
                .query(ScenarioRepository::scenario).optional();
    }

    public Optional<Scenario> findOpenByCluster(String clusterId) {
        return jdbc.sql("""
                        SELECT * FROM ops.scenario
                        WHERE cluster_id = ? AND status IN ('REQUESTED', 'OPTIONS_READY', 'APPLYING')
                        ORDER BY created_at DESC LIMIT 1""")
                .param(clusterId).query(ScenarioRepository::scenario).optional();
    }

    /** True when the cluster was settled without a plan since then, for this roster and at least these crews. */
    public boolean settledSince(String clusterId, long rosterVersion, List<String> crewIds, Instant since) {
        return jdbc.sql("""
                        SELECT count(*) FROM ops.scenario
                        WHERE cluster_id = ? AND status IN ('REJECTED', 'NO_LEGAL_PLAN') AND version = ?
                          AND crew_ids @> ?::text[] AND updated_at >= ?""")
                .params(clusterId, rosterVersion, crewIds.toArray(String[]::new), Timestamp.from(since))
                .query(Long.class).single() > 0;
    }

    /** Requests the solver never answered: REQUESTED to EXPIRED; returns their ids. */
    public List<String> expireRequested(Instant deadlineBefore, Instant now) {
        return jdbc.sql("""
                        UPDATE ops.scenario SET status = 'EXPIRED', updated_at = ?
                        WHERE status = 'REQUESTED' AND deadline < ? RETURNING scenario_id""")
                .params(Timestamp.from(now), Timestamp.from(deadlineBefore)).query(String.class).list();
    }

    /** Approvals cut off halfway, e.g. by a restart: APPLYING back to OPTIONS_READY; returns their ids. */
    public List<String> reopenApplying(Instant startedBefore, Instant now) {
        return jdbc.sql("""
                        UPDATE ops.scenario SET status = 'OPTIONS_READY', updated_at = ?
                        WHERE status = 'APPLYING' AND updated_at < ? RETURNING scenario_id""")
                .params(Timestamp.from(now), Timestamp.from(startedBefore)).query(String.class).list();
    }

    public List<Scenario> list(int limit) {
        return jdbc.sql("SELECT * FROM ops.scenario ORDER BY created_at DESC, scenario_id LIMIT ?").param(limit)
                .query(ScenarioRepository::scenario).list();
    }

    public void updateStatus(String scenarioId, ScenarioStatus status, Instant now) {
        jdbc.sql("UPDATE ops.scenario SET status = ?, updated_at = ? WHERE scenario_id = ?")
                .params(status.name(), Timestamp.from(now), scenarioId).update();
    }

    /** Back to REQUESTED against a new roster version, with a new deadline (re-solve). */
    public void requestAgain(String scenarioId, long rosterVersion, Instant deadline, Instant now) {
        jdbc.sql("""
                        UPDATE ops.scenario SET status = 'REQUESTED', version = ?, deadline = ?, updated_at = ?
                        WHERE scenario_id = ?""")
                .params(rosterVersion, Timestamp.from(deadline), Timestamp.from(now), scenarioId).update();
    }

    /** The scenario's plans are these from now on; earlier ones go, or stay as superseded when a decision names them. */
    public void replaceOptions(String scenarioId, List<RecoveryOption> options) {
        jdbc.sql("""
                        DELETE FROM ops.recovery_option o WHERE o.scenario_id = ?
                          AND NOT EXISTS (SELECT 1 FROM ops.decision d WHERE d.option_id = o.option_id)""")
                .param(scenarioId).update();
        jdbc.sql("UPDATE ops.recovery_option SET superseded = TRUE WHERE scenario_id = ?").param(scenarioId).update();
        options.forEach(o -> insertOption(scenarioId, o));
    }

    /** An id names one plan of one solve, so an id that is there already is the same plan delivered again. */
    private void insertOption(String scenarioId, RecoveryOption o) {
        int crewsChanged = o.crewsChanged() != null ? o.crewsChanged() : 0;
        jdbc.sql("""
                        INSERT INTO ops.recovery_option (option_id, scenario_id, rank, cost, robustness, crews_changed,
                                                         changes, explanation)
                        VALUES (?, ?, ?, ?, ?, ?, ?::jsonb, ?) ON CONFLICT (option_id) DO UPDATE SET superseded = FALSE""")
                .params(o.optionId(), scenarioId, o.rank(), o.cost(), o.robustness(), crewsChanged,
                        EventJson.write(o.changes()), o.explanation())
                .update();
    }

    public List<OptionView> options(String scenarioId) {
        return jdbc.sql("SELECT * FROM ops.recovery_option WHERE scenario_id = ? AND NOT superseded ORDER BY rank, option_id")
                .param(scenarioId).query(ScenarioRepository::option).list();
    }

    public Optional<OptionView> findOption(String optionId) {
        return jdbc.sql("SELECT * FROM ops.recovery_option WHERE option_id = ? AND NOT superseded").param(optionId)
                .query(ScenarioRepository::option).optional();
    }

    private static Scenario scenario(ResultSet rs, int row) throws SQLException {
        return new Scenario(rs.getString("scenario_id"), rs.getString("cluster_id"), strings(rs.getArray("risk_ids")),
                strings(rs.getArray("crew_ids")), ScenarioStatus.valueOf(rs.getString("status")),
                rs.getTimestamp("deadline").toInstant(), rs.getTimestamp("created_at").toInstant(),
                rs.getTimestamp("updated_at").toInstant(), rs.getLong("version"));
    }

    private static OptionView option(ResultSet rs, int row) throws SQLException {
        return new OptionView(rs.getString("option_id"), rs.getString("scenario_id"), rs.getInt("rank"),
                rs.getDouble("cost"), rs.getDouble("robustness"), rs.getInt("crews_changed"),
                EventJson.mapper().readValue(rs.getString("changes"), CHANGES), rs.getString("explanation"));
    }

    private static List<String> strings(Array array) throws SQLException {
        return Arrays.asList((String[]) array.getArray());
    }
}
