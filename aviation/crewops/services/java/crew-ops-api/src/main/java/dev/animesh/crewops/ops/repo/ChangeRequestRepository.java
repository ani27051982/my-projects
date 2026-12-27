// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.repo;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.util.List;
import java.util.Optional;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

import dev.animesh.crewops.ops.domain.ChangeRequest;
import dev.animesh.crewops.ops.domain.ChangeRequestKind;

/** ops.change_request. */
@Repository
public class ChangeRequestRepository {

    private final JdbcClient jdbc;

    public ChangeRequestRepository(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    public void insert(ChangeRequest r) {
        jdbc.sql("""
                        INSERT INTO ops.change_request (request_id, kind, subject, requested_by, status, created_at)
                        VALUES (?, ?, ?, ?, ?, ?)""")
                .params(r.requestId(), r.kind().name(), r.subject(), r.requestedBy(), r.status(),
                        Timestamp.from(r.createdAt()))
                .update();
    }

    public Optional<ChangeRequest> find(String requestId) {
        return jdbc.sql("SELECT * FROM ops.change_request WHERE request_id = ?").param(requestId)
                .query(ChangeRequestRepository::row).optional();
    }

    public List<ChangeRequest> list(int limit) {
        return jdbc.sql("SELECT * FROM ops.change_request ORDER BY created_at DESC, request_id LIMIT ?").param(limit)
                .query(ChangeRequestRepository::row).list();
    }

    /** PENDING -> APPROVED; false when someone else approved it first. */
    public boolean approve(String requestId, String approver) {
        return jdbc.sql("""
                        UPDATE ops.change_request SET status = 'APPROVED', approved_by = ?
                        WHERE request_id = ? AND status = 'PENDING'""")
                .params(approver, requestId).update() == 1;
    }

    /** APPROVED -> FAILED: MLflow refused the promotion. */
    public void failed(String requestId) {
        jdbc.sql("UPDATE ops.change_request SET status = 'FAILED' WHERE request_id = ?").param(requestId).update();
    }

    private static ChangeRequest row(ResultSet rs, int n) throws SQLException {
        return new ChangeRequest(rs.getString("request_id"), ChangeRequestKind.valueOf(rs.getString("kind")),
                rs.getString("subject"), rs.getString("requested_by"), rs.getString("approved_by"),
                rs.getString("status"), rs.getTimestamp("created_at").toInstant());
    }
}
