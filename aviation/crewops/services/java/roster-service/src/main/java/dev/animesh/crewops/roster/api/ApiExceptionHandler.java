// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.api;

import org.springframework.http.HttpStatus;
import org.springframework.http.ProblemDetail;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

import dev.animesh.crewops.roster.domain.CrewNotFoundException;
import dev.animesh.crewops.roster.domain.InvalidChangeException;

@RestControllerAdvice
public class ApiExceptionHandler {

    @ExceptionHandler(InvalidChangeException.class)
    ProblemDetail invalidChange(InvalidChangeException e) {
        return ProblemDetail.forStatusAndDetail(HttpStatus.BAD_REQUEST, e.getMessage());
    }

    @ExceptionHandler(CrewNotFoundException.class)
    ProblemDetail notFound(CrewNotFoundException e) {
        return ProblemDetail.forStatusAndDetail(HttpStatus.NOT_FOUND, e.getMessage());
    }
}
