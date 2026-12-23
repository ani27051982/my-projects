// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.repo;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;

import java.util.List;

import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.simple.JdbcClient;

class RosterRepositoryTest {

    @Test
    void noCrewsMeansNoPairingsAndNoQuery() {
        JdbcClient jdbc = mock(JdbcClient.class);

        assertThat(new RosterRepository(jdbc).currentPairings(List.of())).isEmpty();

        // An empty IN () list is invalid SQL in PostgreSQL, so the query must not be sent at all.
        verifyNoInteractions(jdbc);
    }
}
