// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.support;

import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CopyOnWriteArrayList;

import dev.animesh.crewops.ops.client.MlflowClient;
import dev.animesh.crewops.ops.domain.ModelInfo;
import dev.animesh.crewops.ops.domain.UnprocessableException;
import dev.animesh.crewops.ops.domain.UpstreamException;

/** Records alias calls instead of calling MLflow. */
public class RecordingMlflow implements MlflowClient {

    public final List<String> calls = new CopyOnWriteArrayList<>();
    public final Map<String, String> aliases = new ConcurrentHashMap<>();
    public volatile boolean fail;
    public volatile boolean refuse;

    @Override
    public void setAlias(String name, String alias, String version) {
        if (fail) {
            throw new UpstreamException("MLflow down");
        }
        if (refuse) {
            throw new UnprocessableException("MLflow has no version " + version + " of " + name);
        }
        calls.add(name + "@" + alias + "=" + version);
        aliases.put(name + "@" + alias, version);
    }

    @Override
    public ModelInfo getAlias(String name, String alias) {
        if (fail) {
            throw new UpstreamException("MLflow down");
        }
        String version = aliases.get(name + "@" + alias);
        if (version == null) {
            throw new UpstreamException("no alias " + alias + " on " + name);
        }
        return new ModelInfo(name, alias, version, "run-" + version, ModelInfo.Source.LIVE, Instant.now());
    }
}
