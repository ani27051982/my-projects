// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import com.animesh.commerce.security.Caller;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.stereotype.Component;

/** The one way to load a case for a caller: another tenant's case reads as "not found". */
@Component
public class CaseAccess {
    private final DisruptionCaseRepository cases;

    public CaseAccess(DisruptionCaseRepository cases) {
        this.cases = cases;
    }

    public DisruptionCase find(String caseId, Jwt jwt) {
        String tenant = Caller.tenant(jwt);
        return cases.findById(caseId).filter(item -> item.getTenantId().equals(tenant))
                .orElseThrow(CaseNotFoundException::new);
    }

    /** Same, and the case must not have been decided yet. */
    public DisruptionCase open(String caseId, Jwt jwt) {
        DisruptionCase item = find(caseId, jwt);
        if (item.getStatus() != DisruptionCase.Status.OPEN) throw new CaseStatusException();
        return item;
    }
}
