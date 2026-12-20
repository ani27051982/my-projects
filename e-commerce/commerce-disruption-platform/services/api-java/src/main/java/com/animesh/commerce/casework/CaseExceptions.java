// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

/** Safe domain errors translated by the HTTP advice without leaking internal details. */
class CaseNotFoundException extends RuntimeException { }
class TenantScopeMissingException extends RuntimeException { }
class InvalidIdempotencyKeyException extends RuntimeException { }
class IdempotencyKeyReusedException extends RuntimeException { }
