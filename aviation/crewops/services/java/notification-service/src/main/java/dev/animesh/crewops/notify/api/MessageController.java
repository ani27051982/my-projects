// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.api;

import java.util.List;

import org.springframework.http.HttpStatus;
import org.springframework.http.ProblemDetail;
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

@RestController
public class MessageController {

    private final AckTracker acks;

    public MessageController(AckTracker acks) {
        this.acks = acks;
    }

    @GetMapping("/messages")
    public List<CrewMessage> messages(@RequestParam String crewId) {
        return acks.messagesFor(crewId);
    }

    @PostMapping("/acks/{messageId}")
    public CrewMessage ack(@PathVariable String messageId) {
        return acks.ack(messageId);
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
