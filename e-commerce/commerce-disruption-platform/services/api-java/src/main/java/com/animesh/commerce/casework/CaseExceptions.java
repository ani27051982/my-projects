// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

/** Safe domain errors translated by the HTTP advice without leaking internal details. */
class CaseNotFoundException extends RuntimeException { }

class InvalidIdempotencyKeyException extends RuntimeException { }

class IdempotencyKeyReusedException extends RuntimeException { }

/** The case is not in the state this step needs, for example already decided. */
class CaseStatusException extends RuntimeException { }
