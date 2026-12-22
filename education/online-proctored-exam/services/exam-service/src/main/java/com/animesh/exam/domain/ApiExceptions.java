// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

/** Failures a caller can act on. ApiExceptionHandler maps each one to an HTTP status. */
public final class ApiExceptions {
    private ApiExceptions() { }

    public static class NotFound extends RuntimeException {
        public NotFound(String what) { super(what + " not found"); }
    }

    public static class Forbidden extends RuntimeException {
        public Forbidden(String message) { super(message); }
    }

    public static class Conflict extends RuntimeException {
        public Conflict(String message) { super(message); }
    }

    public static class InvalidRequest extends RuntimeException {
        public InvalidRequest(String message) { super(message); }
    }

    public static class Unavailable extends RuntimeException {
        public Unavailable(String message) { super(message); }
    }
}
