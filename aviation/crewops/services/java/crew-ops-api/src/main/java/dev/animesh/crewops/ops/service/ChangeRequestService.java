// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import java.time.Clock;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import dev.animesh.crewops.ops.client.MlflowClient;
import dev.animesh.crewops.ops.domain.BadRequestException;
import dev.animesh.crewops.ops.domain.ChangeRequest;
import dev.animesh.crewops.ops.domain.ChangeRequestKind;
import dev.animesh.crewops.ops.domain.ConflictException;
import dev.animesh.crewops.ops.domain.ForbiddenException;
import dev.animesh.crewops.ops.domain.NotFoundException;
import dev.animesh.crewops.ops.repo.ChangeRequestRepository;

/**
 * Rule-set and model promotions under four-eyes control: the approver needs the owner role for the
 * kind and must not be the requester. A RULE_SET approval publishes rules.changed.v1; a
 * MODEL_PROMOTION approval points the MLflow "champion" alias at the model version.
 */
@Service
public class ChangeRequestService {

    static final String CHAMPION = "champion";

    private final ChangeRequestRepository repo;
    private final RecoveryRequestPublisher publisher;
    private final MlflowClient mlflow;
    private final AuditLog audit;
    private final Clock clock;

    public ChangeRequestService(ChangeRequestRepository repo, RecoveryRequestPublisher publisher, MlflowClient mlflow,
                                AuditLog audit, Clock clock) {
        this.repo = repo;
        this.publisher = publisher;
        this.mlflow = mlflow;
        this.audit = audit;
        this.clock = clock;
    }

    @Transactional
    public ChangeRequest create(ChangeRequestKind kind, String subject, String requester) {
        if (kind == null) {
            throw new BadRequestException("kind must be RULE_SET or MODEL_PROMOTION");
        }
        String[] parts = ChangeRequest.split(subject);
        if (kind == ChangeRequestKind.RULE_SET) {
            ruleSetVersion(parts[1]);
        }
        ChangeRequest request = new ChangeRequest("cr-" + UUID.randomUUID(), kind, subject, requester, null, "PENDING",
                clock.instant());
        repo.insert(request);
        audit.append(requester, "CHANGE_REQUESTED", request.requestId(), Map.of("kind", kind.name(), "subject", subject));
        return request;
    }

    @Transactional(readOnly = true)
    public List<ChangeRequest> list(int limit) {
        return repo.list(limit);
    }

    @Transactional
    public ChangeRequest approve(String requestId, String approver, Set<String> roles) {
        ChangeRequest request = repo.find(requestId)
                .orElseThrow(() -> new NotFoundException("unknown change request " + requestId));
        if (!"PENDING".equals(request.status())) {
            throw new ConflictException(requestId + " is already " + request.status());
        }
        if (!roles.contains(request.kind().approverRole())) {
            throw new ForbiddenException(request.kind() + " needs role " + request.kind().approverRole());
        }
        if (request.requestedBy().equals(approver)) {
            throw new ForbiddenException("four-eyes rule: the requester cannot approve their own change");
        }
        if (!repo.approve(requestId, approver)) {
            throw new ConflictException(requestId + " was approved by someone else");
        }
        String[] parts = ChangeRequest.split(request.subject());
        switch (request.kind()) {
            case RULE_SET -> publisher.rulesChanged(parts[0], ruleSetVersion(parts[1]), approver);
            case MODEL_PROMOTION -> mlflow.setAlias(parts[0], CHAMPION, parts[1]);
        }
        audit.append(approver, "CHANGE_APPROVED", requestId, Map.of("kind", request.kind().name(),
                "subject", request.subject(), "requested_by", request.requestedBy()));
        return repo.find(requestId).orElseThrow();
    }

    private static int ruleSetVersion(String text) {
        try {
            return Integer.parseInt(text);
        } catch (NumberFormatException e) {
            throw new BadRequestException("a RULE_SET subject must be rule_set_id:version with a whole-number version");
        }
    }
}
