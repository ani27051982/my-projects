// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.Test;
import org.springframework.dao.DataAccessResourceFailureException;

class ApiExceptionHandlerTest {
    @Test
    void aLostDatabaseReadsAsTryAgainLaterWithoutDetails() {
        var answer = new ApiExceptionHandler().databaseAway(new DataAccessResourceFailureException("host db-1 refused"));
        assertThat(answer.getStatusCode().value()).isEqualTo(503);
        assertThat(answer.getHeaders().getFirst("Retry-After")).isEqualTo("10");
        assertThat(new ApiExceptionHandler().versionConflict().getBody()).containsEntry("code", "DOCUMENT_VERSION_CONFLICT");
        assertThat(answer.getBody()).containsEntry("code", "TEMPORARILY_UNAVAILABLE").doesNotContainValue("db-1");
    }
}
