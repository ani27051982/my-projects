// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import java.time.Clock;
import java.time.OffsetDateTime;
import java.util.List;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;

import tools.jackson.databind.JsonNode;

import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.RiskItem;
import dev.animesh.crewops.ops.config.OpsProperties;
import dev.animesh.crewops.ops.domain.RiskBoard;

/**
 * Reads the risk board written by risk-engine: risk:latest holds the run id, risk:board:{runId}
 * the board. A board older than one risk cycle and its budget (crewops.ops.risk-stale-after) keeps its
 * items and is flagged stale; with nothing usable in Redis the board is empty and flagged stale.
 */
@Service
public class RiskBoardReader {

    private static final Logger log = LoggerFactory.getLogger(RiskBoardReader.class);

    private final StringRedisTemplate redis;
    private final OpsProperties props;
    private final Clock clock;

    public RiskBoardReader(StringRedisTemplate redis, OpsProperties props, Clock clock) {
        this.redis = redis;
        this.props = props;
        this.clock = clock;
    }

    public RiskBoard latest() {
        try {
            String runId = redis.opsForValue().get("risk:latest");
            if (runId == null || runId.isBlank()) {
                return RiskBoard.empty();
            }
            runId = runId.strip();
            if (runId.startsWith("\"")) {
                runId = EventJson.mapper().readTree(runId).asString();
            }
            String json = redis.opsForValue().get("risk:board:" + runId);
            if (json == null) {
                return RiskBoard.empty();
            }
            JsonNode board = EventJson.mapper().readTree(json);
            List<RiskItem> items = board.has("items")
                    ? List.of(EventJson.mapper().treeToValue(board.get("items"), RiskItem[].class))
                    : List.of();
            String generatedAt = text(board, "generated_at", null);
            boolean stale = generatedAt == null || OffsetDateTime.parse(generatedAt).toInstant()
                    .isBefore(clock.instant().minus(props.riskStaleAfter()));
            return new RiskBoard(text(board, "run_id", runId), generatedAt,
                    board.hasNonNull("threshold") ? board.get("threshold").asDouble() : null, items, stale);
        } catch (RuntimeException e) {
            log.warn("risk board in Redis is unreadable; serving an empty stale board", e);
            return RiskBoard.empty();
        }
    }

    private static String text(JsonNode node, String field, String fallback) {
        return node.hasNonNull(field) ? node.get(field).asString() : fallback;
    }
}
