// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.guard;

import java.nio.file.Path;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.List;

import dev.animesh.crewops.common.testing.ContractFiles;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/** Reads a shared fixture file into duty periods. */
record FixtureSupport(String name, List<DutyPeriod> history, DutyPeriod proposed, boolean legal,
                      List<String> violations) {

    private static final JsonMapper MAPPER = JsonMapper.builder().build();

    static FixtureSupport load(Path file) {
        JsonNode root = MAPPER.readTree(ContractFiles.read(file));
        List<DutyPeriod> history = new ArrayList<>();
        int i = 0;
        for (JsonNode duty : root.get("history")) {
            history.add(duty("h" + i++, duty));
        }
        List<String> codes = new ArrayList<>();
        root.get("expect").get("violations").forEach(v -> codes.add(v.asString()));
        return new FixtureSupport(root.get("name").asString(), history, duty("proposed", root.get("proposed")),
                root.get("expect").get("legal").asBoolean(), codes);
    }

    private static DutyPeriod duty(String id, JsonNode legs) {
        List<Leg> out = new ArrayList<>();
        for (JsonNode leg : legs) {
            out.add(Leg.flown(OffsetDateTime.parse(leg.get("dep").asString()),
                    OffsetDateTime.parse(leg.get("arr").asString())));
        }
        return new DutyPeriod(id, out);
    }

    @Override
    public String toString() {
        return name;
    }
}
