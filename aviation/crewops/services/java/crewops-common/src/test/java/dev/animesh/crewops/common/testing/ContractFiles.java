// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.testing;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.stream.Stream;

import com.networknt.schema.Error;
import com.networknt.schema.InputFormat;
import com.networknt.schema.Schema;
import com.networknt.schema.SchemaRegistry;
import com.networknt.schema.SpecificationVersion;

/**
 * Finds the shared contracts and rule fixtures from any module directory by walking up until a
 * folder holding {@code contracts/events} and {@code rules/fixtures} is found.
 */
public final class ContractFiles {

    private static final SchemaRegistry REGISTRY = SchemaRegistry.withDefaultDialect(SpecificationVersion.DRAFT_2020_12);

    private ContractFiles() {
    }

    public static Path projectRoot() {
        Path dir = Path.of(System.getProperty("user.dir")).toAbsolutePath();
        for (Path p = dir; p != null; p = p.getParent()) {
            if (Files.isDirectory(p.resolve("contracts/events")) && Files.isDirectory(p.resolve("rules/fixtures"))) {
                return p;
            }
        }
        throw new IllegalStateException("contracts/ and rules/ not found above " + dir);
    }

    public static Path contracts() {
        return projectRoot().resolve("contracts");
    }

    public static Path rulesFile() {
        return projectRoot().resolve("rules/part117.json");
    }

    public static List<Path> fixtures() {
        try (Stream<Path> files = Files.list(projectRoot().resolve("rules/fixtures"))) {
            return files.filter(p -> p.toString().endsWith(".json")).sorted().toList();
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    public static Path databaseSql() {
        return contracts().resolve("database.sql");
    }

    public static String read(Path path) {
        try {
            return Files.readString(path);
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    /** Validation messages for {@code json} against the topic's schema; empty when valid. */
    public static List<String> validateEvent(String topic, String json) {
        Schema schema = REGISTRY.getSchema(read(contracts().resolve("events/" + topic + ".json")), InputFormat.JSON);
        return schema.validate(json, InputFormat.JSON).stream().map(Error::toString).toList();
    }
}
