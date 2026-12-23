// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.api;

import java.util.List;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import dev.animesh.crewops.ops.domain.AuditEntry;
import dev.animesh.crewops.ops.domain.ChainStatus;
import dev.animesh.crewops.ops.service.AuditLog;

@RestController
@RequestMapping("/api/v1/audit")
public class AuditController {

    private final AuditLog audit;

    public AuditController(AuditLog audit) {
        this.audit = audit;
    }

    @GetMapping
    public List<AuditEntry> latest(@RequestParam(defaultValue = "100") int limit,
                                   @RequestParam(required = false) String subject) {
        return audit.latest(Math.clamp(limit, 1, 1000), subject);
    }

    @GetMapping("/verify")
    public ChainStatus verify() {
        return audit.verify();
    }
}
