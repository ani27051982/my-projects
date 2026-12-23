// Author: Animesh Kumar Dubey
package com.animesh.payments.api;

import com.animesh.payments.payout.PayoutService.IdempotencyConflictException;
import com.animesh.payments.payout.PayoutService.PayoutNotFoundException;
import com.animesh.payments.review.ReasonReviewService.ReviewNotFoundException;
import com.animesh.payments.webhook.WebhookService.InvalidCallbackException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataAccessException;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.web.client.RestClientException;
import org.springframework.http.ProblemDetail;
import org.springframework.http.ResponseEntity;
import org.springframework.transaction.TransactionException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.servlet.mvc.method.annotation.ResponseEntityExceptionHandler;

/** Problem-detail responses; standard validation errors come from the base class. */
@RestControllerAdvice
public class ApiExceptionHandler extends ResponseEntityExceptionHandler {
    private static final Logger LOG = LoggerFactory.getLogger(ApiExceptionHandler.class);

    @ExceptionHandler(IdempotencyConflictException.class)
    ProblemDetail conflict(IdempotencyConflictException error) {
        return ProblemDetail.forStatusAndDetail(HttpStatus.CONFLICT, error.getMessage());
    }

    @ExceptionHandler(PayoutNotFoundException.class)
    ProblemDetail notFound(PayoutNotFoundException error) {
        return ProblemDetail.forStatusAndDetail(HttpStatus.NOT_FOUND, error.getMessage());
    }

    @ExceptionHandler(InvalidCallbackException.class)
    ProblemDetail invalidCallback(InvalidCallbackException error) {
        return ProblemDetail.forStatusAndDetail(HttpStatus.BAD_REQUEST, error.getMessage());
    }

    @ExceptionHandler(ReviewNotFoundException.class)
    ProblemDetail reviewNotFound(ReviewNotFoundException error) {
        return ProblemDetail.forStatusAndDetail(HttpStatus.NOT_FOUND, error.getMessage());
    }

    @ExceptionHandler(IllegalArgumentException.class)
    ProblemDetail badValue(IllegalArgumentException error) {
        return ProblemDetail.forStatusAndDetail(HttpStatus.BAD_REQUEST, error.getMessage());
    }

    @ExceptionHandler(IllegalStateException.class)
    ProblemDetail conflict(IllegalStateException error) {
        return ProblemDetail.forStatusAndDetail(HttpStatus.CONFLICT, error.getMessage());
    }

    @ExceptionHandler(RestClientException.class)
    ProblemDetail policyUnavailable(RestClientException error) {
        return ProblemDetail.forStatusAndDetail(HttpStatus.BAD_GATEWAY, "The route policy service did not answer");
    }

    /** Nothing was accepted, and repeating the request with the same key is always safe. */
    @ExceptionHandler({DataAccessException.class, TransactionException.class})
    ResponseEntity<ProblemDetail> databaseUnavailable(RuntimeException error) {
        LOG.error("The database did not answer", error);
        return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE).header(HttpHeaders.RETRY_AFTER, "10")
                .body(ProblemDetail.forStatusAndDetail(HttpStatus.SERVICE_UNAVAILABLE,
                        "The payout store cannot be reached. Send the same request again with the same Idempotency-Key."));
    }

    /** Anything unforeseen. The details go to the log and not to the caller. */
    @ExceptionHandler(Exception.class)
    ProblemDetail unexpected(Exception error) {
        LOG.error("Unexpected error", error);
        return ProblemDetail.forStatusAndDetail(HttpStatus.INTERNAL_SERVER_ERROR, "Something went wrong on our side");
    }
}
