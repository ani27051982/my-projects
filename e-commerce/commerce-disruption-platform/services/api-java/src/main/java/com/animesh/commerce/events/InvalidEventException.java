// Author: Animesh Kumar Dubey
package com.animesh.commerce.events;

/** An event that can never succeed (bad JSON, wrong schema, too old); it skips retries. */
public class InvalidEventException extends RuntimeException {
    public InvalidEventException(String message) {
        super(message);
    }
}
