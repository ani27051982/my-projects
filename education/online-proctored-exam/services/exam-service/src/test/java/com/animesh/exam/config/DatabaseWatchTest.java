// Author: Animesh Kumar Dubey
package com.animesh.exam.config;

import static org.assertj.core.api.Assertions.assertThat;

import com.mongodb.ServerAddress;
import com.mongodb.connection.ClusterConnectionMode;
import com.mongodb.connection.ClusterDescription;
import com.mongodb.connection.ClusterId;
import com.mongodb.connection.ClusterType;
import com.mongodb.connection.ServerConnectionState;
import com.mongodb.connection.ServerDescription;
import com.mongodb.connection.ServerType;
import com.mongodb.event.ClusterDescriptionChangedEvent;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import java.util.List;
import org.junit.jupiter.api.Test;

class DatabaseWatchTest {
    private final SimpleMeterRegistry metrics = new SimpleMeterRegistry();
    private final DatabaseWatch watch = new DatabaseWatch(metrics);

    @Test
    void showsAStoppedServerAndTheTimeWithoutAMainOne() {
        seen(server("a", ServerType.REPLICA_SET_PRIMARY), server("b", ServerType.REPLICA_SET_SECONDARY));
        assertThat(unreachable()).isZero();
        assertThat(mainServers()).isOne();

        seen(server("a", null), server("b", ServerType.REPLICA_SET_SECONDARY));
        assertThat(unreachable()).isOne();
        assertThat(mainServers()).isZero();

        seen(server("a", null), server("b", ServerType.REPLICA_SET_PRIMARY));
        assertThat(unreachable()).isOne();
        assertThat(mainServers()).isOne();
    }

    private void seen(ServerDescription... servers) {
        var now = new ClusterDescription(ClusterConnectionMode.MULTIPLE, ClusterType.REPLICA_SET, List.of(servers));
        watch.clusterDescriptionChanged(new ClusterDescriptionChangedEvent(new ClusterId(), now, now));
    }

    private static ServerDescription server(String host, ServerType type) {
        var server = ServerDescription.builder().address(new ServerAddress(host));
        return type == null ? server.state(ServerConnectionState.CONNECTING).build()
                : server.state(ServerConnectionState.CONNECTED).ok(true).type(type).build();
    }

    private double unreachable() {
        return metrics.get("exam.database.servers.unreachable").gauge().value();
    }

    private double mainServers() {
        return metrics.get("exam.database.main.server").gauge().value();
    }
}
