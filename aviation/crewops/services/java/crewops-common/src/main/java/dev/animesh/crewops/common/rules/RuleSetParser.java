// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.rules;

import java.io.IOException;
import java.io.InputStream;
import java.io.UncheckedIOException;
import java.time.LocalTime;
import java.util.ArrayList;
import java.util.List;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/**
 * Reads a rule set from its JSON form. Unknown rule types are rejected so a new rule can never be
 * silently ignored by the guard.
 */
public final class RuleSetParser {

    public static final String DEFAULT_RESOURCE = "/rules/part117.json";

    private static final JsonMapper MAPPER = JsonMapper.builder().build();

    private RuleSetParser() {
    }

    public static RuleSet parse(String json) {
        return parse(MAPPER.readTree(json));
    }

    /** The bundled copy of rules/part117.json. */
    public static RuleSet bundledDefault() {
        return read(RuleSetParser.class.getResourceAsStream(DEFAULT_RESOURCE), DEFAULT_RESOURCE);
    }

    /**
     * Reads, closes and parses {@code in}; {@code in} is null when the resource {@code name} was not found.
     * The bytes are read here rather than by Jackson, so a failed read or close surfaces as an
     * UncheckedIOException naming the resource.
     */
    static RuleSet read(InputStream in, String name) {
        if (in == null) {
            throw new IllegalStateException("missing " + name);
        }
        byte[] json;
        try (InputStream stream = in) {
            json = stream.readAllBytes();
        } catch (IOException e) {
            throw new UncheckedIOException("cannot read " + name, e);
        }
        return parse(MAPPER.readTree(json));
    }

    public static RuleSet parse(JsonNode root) {
        List<Rule> rules = new ArrayList<>();
        for (JsonNode r : required(root, "rules")) {
            rules.add(parseRule(r));
        }
        return new RuleSet(
                required(root, "rule_set_id").asString(),
                required(root, "version").asInt(),
                required(root, "report_before_departure_minutes").asInt(),
                required(root, "release_after_arrival_minutes").asInt(),
                rules);
    }

    private static Rule parseRule(JsonNode r) {
        String code = required(r, "code").asString();
        String type = required(r, "type").asString();
        return switch (type) {
            case "fdp_max_table" -> {
                List<Rule.FdpBand> bands = new ArrayList<>();
                for (JsonNode b : required(r, "bands")) {
                    List<Double> hours = new ArrayList<>();
                    required(b, "hours").forEach(h -> hours.add(h.asDouble()));
                    bands.add(new Rule.FdpBand(time(b, "from"), time(b, "to"), hours));
                }
                yield new Rule.FdpMaxTable(code, bands);
            }
            case "flight_time_max_table" -> {
                List<Rule.FlightTimeBand> bands = new ArrayList<>();
                for (JsonNode b : required(r, "bands")) {
                    bands.add(new Rule.FlightTimeBand(time(b, "from"), time(b, "to"), required(b, "hours").asDouble()));
                }
                yield new Rule.FlightTimeMaxTable(code, bands);
            }
            case "min_rest" -> new Rule.MinRest(code, required(r, "hours").asDouble());
            case "cumulative_fdp" -> new Rule.CumulativeFdp(code,
                    required(r, "window_hours").asDouble(), required(r, "max_hours").asDouble());
            case "cumulative_flight_time" -> new Rule.CumulativeFlightTime(code,
                    required(r, "window_hours").asDouble(), required(r, "max_hours").asDouble());
            default -> throw new IllegalArgumentException("unknown rule type: " + type);
        };
    }

    private static LocalTime time(JsonNode node, String field) {
        return LocalTime.parse(required(node, field).asString());
    }

    private static JsonNode required(JsonNode node, String field) {
        JsonNode value = node.get(field);
        if (value == null || value.isNull()) {
            throw new IllegalArgumentException("rule set field missing: " + field);
        }
        return value;
    }
}
