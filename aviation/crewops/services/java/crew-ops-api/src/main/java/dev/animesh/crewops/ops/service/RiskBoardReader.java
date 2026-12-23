// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import java.util.List;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;

import tools.jackson.databind.JsonNode;

import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.RiskItem;
import dev.animesh.crewops.ops.domain.RiskBoard;

/**
 * Reads the risk board written by risk-engine: risk:latest holds the run id, risk:board:{runId}
 * the board. With nothing usable in Redis the board is empty and flagged stale.
 */
@Service
public class RiskBoardReader {

    private static final Logger log = LoggerFactory.getLogger(RiskBoardReader.class);

    private final StringRedisTemplate redis;

    public RiskBoardReader(StringRedisTemplate redis) {
        this.redis = redis;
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
            return new RiskBoard(text(board, "run_id", runId), text(board, "generated_at", null),
                    board.hasNonNull("threshold") ? board.get("threshold").asDouble() : null, items, false);
        } catch (RuntimeException e) {
            log.warn("risk board in Redis is unreadable; serving an empty stale board", e);
            return RiskBoard.empty();
        }
    }

    private static String text(JsonNode node, String field, String fallback) {
        return node.hasNonNull(field) ? node.get(field).asString() : fallback;
    }
}
