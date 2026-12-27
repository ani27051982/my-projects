// Author: Animesh Kumar Dubey
package com.animesh.exam.support;

import com.animesh.exam.domain.ApiExceptions.Forbidden;
import java.util.Arrays;
import java.util.List;

/** Who is calling. In production every part comes from a verified token, see ProductionSecurityConfiguration. */
public record Caller(String tenantId, String userId, String role) {
    public static final String TENANT_HEADER = "X-Tenant-ID";
    public static final String USER_HEADER = "X-User-ID";
    public static final String ROLE_HEADER = "X-User-Role";

    public static final String STUDENT = "student";
    public static final String INSTRUCTOR = "instructor";
    public static final String REVIEWER = "reviewer";
    public static final String ADMIN = "admin";

    public Caller requireStudent() { return require(STUDENT); }
    public Caller requireInstructor() { return require(INSTRUCTOR, ADMIN); }
    public Caller requireReviewer() { return require(REVIEWER, ADMIN); }
    /** Anybody who isn't known as staff sees no more than a student. */
    public boolean isStudent() { return !List.of(INSTRUCTOR, REVIEWER, ADMIN).contains(role); }

    private Caller require(String... allowed) {
        if (!Arrays.asList(allowed).contains(role)) {
            throw new Forbidden("this needs the role " + String.join(" or ", allowed));
        }
        return this;
    }
}
