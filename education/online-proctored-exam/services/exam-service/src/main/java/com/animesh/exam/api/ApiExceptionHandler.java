// Author: Animesh Kumar Dubey
package com.animesh.exam.api;

import com.animesh.exam.domain.ApiExceptions.Conflict;
import com.animesh.exam.domain.ApiExceptions.Forbidden;
import com.animesh.exam.domain.ApiExceptions.InvalidRequest;
import com.animesh.exam.domain.ApiExceptions.NotFound;
import com.animesh.exam.domain.ApiExceptions.Unavailable;
import java.time.Instant;
import java.util.stream.Collectors;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.validation.FieldError;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.MissingRequestValueException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.method.annotation.HandlerMethodValidationException;
import org.springframework.web.method.annotation.MethodArgumentTypeMismatchException;

@RestControllerAdvice
public class ApiExceptionHandler {
    @ExceptionHandler(NotFound.class)
    ResponseEntity<ErrorBody> notFound(NotFound error) { return body(HttpStatus.NOT_FOUND, "NOT_FOUND", error.getMessage()); }

    @ExceptionHandler(Forbidden.class)
    ResponseEntity<ErrorBody> forbidden(Forbidden error) { return body(HttpStatus.FORBIDDEN, "FORBIDDEN", error.getMessage()); }

    @ExceptionHandler(Conflict.class)
    ResponseEntity<ErrorBody> conflict(Conflict error) { return body(HttpStatus.CONFLICT, "CONFLICT", error.getMessage()); }

    @ExceptionHandler(Unavailable.class)
    ResponseEntity<ErrorBody> unavailable(Unavailable error) {
        return body(HttpStatus.SERVICE_UNAVAILABLE, "UNAVAILABLE", error.getMessage());
    }

    @ExceptionHandler(InvalidRequest.class)
    ResponseEntity<ErrorBody> invalid(InvalidRequest error) { return invalid(error.getMessage()); }

    @ExceptionHandler(MethodArgumentNotValidException.class)
    ResponseEntity<ErrorBody> invalidBody(MethodArgumentNotValidException error) { return invalid(fieldMessages(error.getFieldErrors().stream())); }

    /** Raised instead of the one above when the method also has constraints on a header or a parameter. */
    @ExceptionHandler(HandlerMethodValidationException.class)
    ResponseEntity<ErrorBody> invalidArguments(HandlerMethodValidationException error) {
        return invalid(error.getAllErrors().stream()
                .map(problem -> problem instanceof FieldError field ? describe(field) : problem.getDefaultMessage())
                .sorted().collect(Collectors.joining("; ")));
    }

    @ExceptionHandler({MissingRequestValueException.class, MethodArgumentTypeMismatchException.class, HttpMessageNotReadableException.class})
    ResponseEntity<ErrorBody> unreadable(Exception error) {
        return invalid(error instanceof MissingRequestValueException ? error.getMessage() : "the request could not be read");
    }

    private static String fieldMessages(java.util.stream.Stream<FieldError> errors) {
        return errors.map(ApiExceptionHandler::describe).sorted().collect(Collectors.joining("; "));
    }

    private static String describe(FieldError error) { return error.getField() + " " + error.getDefaultMessage(); }

    private static ResponseEntity<ErrorBody> invalid(String message) { return body(HttpStatus.BAD_REQUEST, "INVALID_REQUEST", message); }

    private static ResponseEntity<ErrorBody> body(HttpStatus status, String code, String message) {
        return ResponseEntity.status(status).body(new ErrorBody(new ErrorBody.Detail(code, message), Instant.now()));
    }

    public record ErrorBody(Detail error, Instant timestamp) {
        public record Detail(String code, String message) { }
    }
}
