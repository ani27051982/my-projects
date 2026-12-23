// Author: Animesh Kumar Dubey
package com.animesh.exam.gateway;

import java.util.regex.Pattern;

/**
 * What a request is for. Every person has a separate allowance per lane, so a browser that sends too many
 * measurements or searches never uses up the allowance for saving answers. The exam service sorts requests
 * the same way when it decides who waits.
 */
enum Lane {
    ANSWERS, MEASUREMENTS, OTHER;

    private static final Pattern MEASURING = Pattern.compile("POST /api/v1/attempts/[^/]+/proctor/windows");
    private static final Pattern ANSWERING = Pattern.compile("GET /api/v1/exams/[^/]+(/attempts/current)?"
            + "|POST /api/v1/exams/[^/]+/attempts|GET /api/v1/attempts/[^/]+|PUT /api/v1/attempts/[^/]+/answers"
            + "|POST /api/v1/attempts/[^/]+/submit|(GET|PUT|DELETE) /api/v1/attempts/[^/]+/proctor(/consent)?"
            + "|GET /api/v1/proctoring/notice");

    static Lane of(String method, String path) {
        String request = method + " " + path;
        if (ANSWERING.matcher(request).matches()) return ANSWERS;
        return MEASURING.matcher(request).matches() ? MEASUREMENTS : OTHER;
    }
}
