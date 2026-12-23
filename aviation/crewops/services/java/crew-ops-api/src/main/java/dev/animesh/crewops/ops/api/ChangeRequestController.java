// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.api;

import java.util.List;

import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import dev.animesh.crewops.ops.domain.ChangeRequest;
import dev.animesh.crewops.ops.domain.ChangeRequestKind;
import dev.animesh.crewops.ops.service.ChangeRequestService;

@RestController
@RequestMapping("/api/v1/change-requests")
public class ChangeRequestController {

    public record CreateRequest(ChangeRequestKind kind, String subject) {
    }

    private final ChangeRequestService service;

    public ChangeRequestController(ChangeRequestService service) {
        this.service = service;
    }

    @GetMapping
    public List<ChangeRequest> list(@RequestParam(defaultValue = "50") int limit) {
        return service.list(Math.clamp(limit, 1, 500));
    }

    @PostMapping
    public ResponseEntity<ChangeRequest> create(@RequestBody CreateRequest body, Authentication auth) {
        return ResponseEntity.status(HttpStatus.CREATED).body(service.create(body.kind(), body.subject(), auth.getName()));
    }

    @PostMapping("/{id}/approve")
    public ChangeRequest approve(@PathVariable String id, Authentication auth) {
        CurrentUser user = CurrentUser.of(auth);
        return service.approve(id, user.name(), user.roles());
    }
}
