// Author: Animesh Kumar Dubey
package com.animesh.commerce.config;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.mockStatic;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.animesh.commerce.CommerceApiApplication;
import com.animesh.commerce.investigation.InvestigationService;
import com.animesh.commerce.knowledge.KnowledgeSaga;
import com.animesh.commerce.outbox.OutboxRelay;
import io.opentelemetry.api.OpenTelemetry;
import java.time.Clock;
import org.junit.jupiter.api.Test;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;

class ConfigTest {
    @Test
    void timersWorkUntilNothingIsDue() {
        OutboxRelay outbox = mock(OutboxRelay.class);
        KnowledgeSaga knowledge = mock(KnowledgeSaga.class);
        InvestigationService investigations = mock(InvestigationService.class);
        when(outbox.relayDue()).thenReturn(50, 3, 0);
        when(knowledge.runDue()).thenReturn(1, 0);
        Schedules schedules = new Schedules(outbox, knowledge, investigations);
        schedules.sendOutbox();
        schedules.runKnowledgeSaga();
        schedules.expireInvestigations();
        schedules.cleanUp();
        verify(outbox, times(3)).relayDue();
        verify(knowledge, times(2)).runDue();
        verify(investigations).expire();
        verify(outbox).cleanUp();
    }

    @Test
    void logsAreSentOnceTheExporterExists() {
        LogExport export = new LogExport(OpenTelemetry.noop());
        assertThat(export.isRunning()).isFalse();
        export.start();
        assertThat(export.isRunning()).isTrue();
        export.stop();
        assertThat(export.isRunning()).isFalse();
    }

    @Test
    void theRealClockIsUsedUnlessATestBringsItsOwn() {
        new ApplicationContextRunner().withUserConfiguration(com.animesh.commerce.events.EventIntakeConfiguration.class)
                .run(context -> assertThat(context.getBean(Clock.class)).isEqualTo(Clock.systemUTC()));
    }

    @Test
    void mainStartsTheApplication() {
        try (var spring = mockStatic(SpringApplication.class)) {
            CommerceApiApplication.main(new String[] {"--x"});
            spring.verify(() -> SpringApplication.run(CommerceApiApplication.class, new String[] {"--x"}));
        }
        assertThat(new CommerceApiApplication()).isNotNull();
    }
}
