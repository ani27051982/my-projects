// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.testing;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.time.Duration;
import java.util.function.BooleanSupplier;

import org.junit.jupiter.api.Assumptions;
import org.testcontainers.containers.Network;
import org.testcontainers.toxiproxy.ToxiproxyContainer;
import org.testcontainers.utility.DockerImageName;

import eu.rekawek.toxiproxy.Proxy;
import eu.rekawek.toxiproxy.ToxiproxyClient;
import eu.rekawek.toxiproxy.model.ToxicDirection;

/**
 * Toxiproxy for the *FailureIT tests: each dependency is reached through a named proxy that a test
 * can cut ({@link Link#cut()}), slow down ({@link Link#latency(Duration)}) and restore.
 * <p>
 * The image is the system property {@value #IMAGE_PROPERTY} (Maven property of the same name). The
 * default is the Docker Hub image because ghcr.io is not reachable from every build machine; CI can
 * pass {@code -Dtoxiproxy.image=ghcr.io/shopify/toxiproxy:2.12.0}. When the image cannot be pulled
 * the test class is skipped (an assumption), not failed, and says why: start it in a static
 * initialiser with {@link #startOrNull(Network)} and call {@link #assumeRunning(FailureLab)} from
 * {@code @BeforeAll}.
 */
public final class FailureLab implements AutoCloseable {

    public static final String IMAGE_PROPERTY = "toxiproxy.image";
    public static final String DEFAULT_IMAGE = "shopify/toxiproxy:2.1.4";
    /** Proxies listen on 8666 upwards inside the container. */
    private static final int FIRST_PORT = 8666;

    private final ToxiproxyContainer container;
    private final ToxiproxyClient client;
    private int next = FIRST_PORT;

    private FailureLab(ToxiproxyContainer container) {
        this.container = container;
        this.client = new ToxiproxyClient(container.getHost(), container.getControlPort());
    }

    public static DockerImageName image() {
        String name = System.getProperty(IMAGE_PROPERTY, "");
        return DockerImageName.parse(name.isBlank() ? DEFAULT_IMAGE : name);
    }

    private static volatile String unavailable = "not started";

    /** Starts Toxiproxy on the network; null (and the reason kept) when the image is unavailable. */
    public static FailureLab startOrNull(Network network) {
        ToxiproxyContainer container = new ToxiproxyContainer(image()).withNetwork(network).withNetworkAliases("toxiproxy");
        try {
            container.start();
            return new FailureLab(container);
        } catch (RuntimeException e) {
            container.close();
            unavailable = "Toxiproxy image " + image() + " is not available here (" + e.getMessage()
                    + "); set -D" + IMAGE_PROPERTY + " to an image this machine can pull";
            return null;
        }
    }

    /** Skips the calling test class when Toxiproxy could not be started. */
    public static void assumeRunning(FailureLab lab) {
        Assumptions.assumeTrue(lab != null, () -> unavailable);
    }

    /** A proxy to {@code upstream} (host:port as seen inside the Docker network). */
    public Link link(String name, String upstream) {
        int port = next++;
        try {
            Proxy proxy = client.createProxy(name, "0.0.0.0:" + port, upstream);
            return new Link(proxy, container.getHost(), container.getMappedPort(port));
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    /** Waits until the condition holds, polling every 200 ms. */
    public static void await(Duration atMost, BooleanSupplier condition, String what) {
        long deadline = System.nanoTime() + atMost.toNanos();
        while (!condition.getAsBoolean()) {
            if (System.nanoTime() > deadline) {
                throw new AssertionError("timed out after " + atMost + " waiting for: " + what);
            }
            try {
                Thread.sleep(200);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new AssertionError("interrupted while waiting for: " + what, e);
            }
        }
    }

    @Override
    public void close() {
        container.close();
    }

    /** One proxied dependency as the service under test sees it. */
    public static final class Link {

        private final Proxy proxy;
        private final String host;
        private final int port;

        Link(Proxy proxy, String host, int port) {
            this.proxy = proxy;
            this.host = host;
            this.port = port;
        }

        public String host() {
            return host;
        }

        public int port() {
            return port;
        }

        public String hostAndPort() {
            return host + ":" + port;
        }

        /** Closes every open connection and refuses new ones, like a dead host or a cut cable. */
        public void cut() {
            try {
                proxy.disable();
            } catch (IOException e) {
                throw new UncheckedIOException(e);
            }
        }

        /** Adds the given delay to every answer from the upstream. */
        public void latency(Duration delay) {
            try {
                proxy.toxics().latency("latency", ToxicDirection.DOWNSTREAM, delay.toMillis());
            } catch (IOException e) {
                throw new UncheckedIOException(e);
            }
        }

        /** Re-enables the proxy and removes every toxic. */
        public void restore() {
            try {
                proxy.enable();
                for (var toxic : proxy.toxics().getAll()) {
                    toxic.remove();
                }
            } catch (IOException e) {
                throw new UncheckedIOException(e);
            }
        }
    }
}
