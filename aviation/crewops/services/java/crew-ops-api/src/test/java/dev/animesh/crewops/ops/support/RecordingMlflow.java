// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.support;

import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;

import dev.animesh.crewops.ops.client.MlflowClient;
import dev.animesh.crewops.ops.domain.UpstreamException;

/** Records alias calls instead of calling MLflow. */
public class RecordingMlflow implements MlflowClient {

    public final List<String> calls = new CopyOnWriteArrayList<>();
    public volatile boolean fail;

    @Override
    public void setAlias(String name, String alias, String version) {
        if (fail) {
            throw new UpstreamException("MLflow down");
        }
        calls.add(name + "@" + alias + "=" + version);
    }
}
