// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

/** 422: the request is well formed but cannot be processed, e.g. an Idempotency-Key reused for another request. */
public class UnprocessableException extends RuntimeException {

    public UnprocessableException(String message) {
        super(message);
    }
}
