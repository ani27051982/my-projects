// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.guard;

import static org.assertj.core.api.Assertions.assertThat;

import java.nio.file.Path;
import java.util.List;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.MethodSource;

import dev.animesh.crewops.common.rules.RuleSetParser;
import dev.animesh.crewops.common.testing.ContractFiles;

/** Every shared fixture must get exactly the expected verdict; Python runs the same files. */
class LegalityGuardFixturesTest {

    private static final LegalityGuard GUARD =
            new LegalityGuard(RuleSetParser.parse(ContractFiles.read(ContractFiles.rulesFile())));

    static List<Path> fixtures() {
        return ContractFiles.fixtures();
    }

    @Test
    void allFourteenFixturesArePresent() {
        assertThat(fixtures()).hasSize(14);
    }

    @ParameterizedTest(name = "{0}")
    @MethodSource("fixtures")
    void matchesExpectedVerdict(Path file) {
        FixtureSupport fixture = FixtureSupport.load(file);

        Verdict verdict = GUARD.check(fixture.history(), fixture.proposed());

        assertThat(verdict.legal()).as(fixture.name() + " legal").isEqualTo(fixture.legal());
        assertThat(verdict.codes()).as(fixture.name() + " codes").containsExactlyElementsOf(fixture.violations());
    }
}
