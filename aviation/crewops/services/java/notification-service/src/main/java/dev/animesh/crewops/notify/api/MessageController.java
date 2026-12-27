// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.api;

import java.util.List;
import java.util.Set;

import org.springframework.http.HttpStatus;
import org.springframework.http.ProblemDetail;
import org.springframework.security.access.AccessDeniedException;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.GrantedAuthority;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import dev.animesh.crewops.notify.domain.CrewMessage;
import dev.animesh.crewops.notify.domain.MessageNotFoundException;
import dev.animesh.crewops.notify.domain.NotAcknowledgeableException;
import dev.animesh.crewops.notify.service.AckTracker;

/**
 * What a crew was told, and its acknowledgement. A crew member sees and acknowledges only their own messages:
 * the token's {@code crew_id} claim has to name the crew. Ops roles may read every crew's messages; a
 * controller or scheduler may acknowledge for a crew, for example after a phone call.
 */
@RestController
public class MessageController {

    private static final Set<String> READ_ALL = Set.of("ROLE_controller", "ROLE_scheduler", "ROLE_viewer");
    private static final Set<String> ACK_FOR_CREW = Set.of("ROLE_controller", "ROLE_scheduler");

    private final AckTracker acks;

    public MessageController(AckTracker acks) {
        this.acks = acks;
    }

    @GetMapping("/messages")
    public List<CrewMessage> messages(@RequestParam String crewId, Authentication caller) {
        requireCrewOr(READ_ALL, crewId, caller);
        return acks.messagesFor(crewId);
    }

    @PostMapping("/acks/{messageId}")
    public CrewMessage ack(@PathVariable String messageId, Authentication caller) {
        requireCrewOr(ACK_FOR_CREW, acks.message(messageId).crewId(), caller);
        return acks.ack(messageId);
    }

    private static void requireCrewOr(Set<String> roles, String crewId, Authentication caller) {
        boolean own = caller instanceof JwtAuthenticationToken jwt
                && crewId.equals(jwt.getToken().getClaimAsString("crew_id"));
        if (!own && caller.getAuthorities().stream().map(GrantedAuthority::getAuthority).noneMatch(roles::contains)) {
            throw new AccessDeniedException("this message is for another crew member");
        }
    }

    @ExceptionHandler(MessageNotFoundException.class)
    ProblemDetail notFound(MessageNotFoundException e) {
        return ProblemDetail.forStatusAndDetail(HttpStatus.NOT_FOUND, e.getMessage());
    }

    @ExceptionHandler(NotAcknowledgeableException.class)
    ProblemDetail conflict(NotAcknowledgeableException e) {
        return ProblemDetail.forStatusAndDetail(HttpStatus.CONFLICT, e.getMessage());
    }
}
