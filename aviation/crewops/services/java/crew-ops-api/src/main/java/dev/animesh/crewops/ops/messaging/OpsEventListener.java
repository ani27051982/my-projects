// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.messaging;

import java.util.HashMap;
import java.util.Map;

import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

import dev.animesh.crewops.common.events.BriefingReady;
import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.RecoveryOptions;
import dev.animesh.crewops.common.events.RiskItemsEvent;
import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.ops.service.AuditLog;
import dev.animesh.crewops.ops.service.ScenarioService;
import dev.animesh.crewops.ops.service.ScenarioStream;

/** Kafka consumers of crew-ops-api. */
@Component
public class OpsEventListener {

    private final ScenarioService scenarios;
    private final AuditLog audit;
    private final ScenarioStream stream;

    public OpsEventListener(ScenarioService scenarios, AuditLog audit, ScenarioStream stream) {
        this.scenarios = scenarios;
        this.audit = audit;
        this.stream = stream;
    }

    @KafkaListener(topics = Topics.RISK_ITEMS, groupId = "${spring.application.name}")
    public void onRiskItems(String payload) {
        RiskItemsEvent event = EventJson.read(payload, RiskItemsEvent.class);
        scenarios.onRiskItems(event);
        stream.publish("risk", Map.of("run_id", event.runId(), "items", event.items().size()));
    }

    @KafkaListener(topics = Topics.RECOVERY_OPTIONS, groupId = "${spring.application.name}")
    public void onRecoveryOptions(String payload) {
        scenarios.onOptions(EventJson.read(payload, RecoveryOptions.class));
    }

    @KafkaListener(topics = Topics.BRIEFING_READY, groupId = "${spring.application.name}")
    public void onBriefingReady(String payload) {
        BriefingReady event = EventJson.read(payload, BriefingReady.class);
        Map<String, Object> detail = new HashMap<>();
        detail.put("shift_id", event.shiftId());
        detail.put("version", event.version());
        detail.put("grounded", event.grounded());
        detail.put("template_fallback", Boolean.TRUE.equals(event.templateFallback()));
        audit.append("briefing-service", "BRIEFING_READY", event.briefingId(), detail);
        stream.publish("briefing", event);
    }
}
