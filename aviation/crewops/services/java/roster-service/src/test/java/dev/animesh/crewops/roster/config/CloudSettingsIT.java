// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.config;

import static org.assertj.core.api.Assertions.assertThat;

import java.nio.file.Files;
import java.nio.file.Path;
import java.security.Key;
import java.security.KeyStore;
import java.util.Base64;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.boot.autoconfigure.AutoConfigurations;
import org.springframework.boot.autoconfigure.ssl.SslAutoConfiguration;
import org.springframework.boot.data.redis.autoconfigure.DataRedisAutoConfiguration;
import org.springframework.boot.kafka.autoconfigure.KafkaAutoConfiguration;
import org.springframework.boot.kafka.autoconfigure.KafkaProperties;
import org.springframework.boot.test.context.ConfigDataApplicationContextInitializer;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.core.env.SystemEnvironmentPropertySource;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.images.builder.Transferable;

/** The environment variables the Helm chart sets for a cloud's Kafka and Redis reach the clients of this service. */
class CloudSettingsIT {

    private final ApplicationContextRunner runner = new ApplicationContextRunner()
            .withInitializer(new ConfigDataApplicationContextInitializer())
            .withConfiguration(AutoConfigurations.of(SslAutoConfiguration.class, KafkaAutoConfiguration.class,
                    DataRedisAutoConfiguration.class));

    @Test
    void kafkaSignInFromTheChart() {
        String jaas = "org.apache.kafka.common.security.plain.PlainLoginModule required "
                + "username=\"$ConnectionString\" password=\"Endpoint=sb://example/;SharedAccessKey=abc=\";";
        runner.withInitializer(environment(Map.of(
                "SPRING_KAFKA_SECURITY_PROTOCOL", "SASL_SSL",
                "SPRING_KAFKA_PROPERTIES_SASL_MECHANISM", "PLAIN",
                "SPRING_KAFKA_PROPERTIES_SASL_JAAS_CONFIG", jaas,
                "SPRING_KAFKA_PROPERTIES_SASL_CLIENT_CALLBACK_HANDLER_CLASS", "a.Handler"))).run(context -> {
                    KafkaProperties kafka = context.getBean(KafkaProperties.class);
                    for (Map<String, Object> client : List.of(kafka.buildProducerProperties(),
                            kafka.buildConsumerProperties(), kafka.buildAdminProperties())) {
                        assertThat(client).containsEntry("security.protocol", "SASL_SSL")
                                .containsEntry("sasl.mechanism", "PLAIN").containsEntry("sasl.jaas.config", jaas)
                                .containsEntry("sasl.client.callback.handler.class", "a.Handler");
                    }
                });
    }

    @Test
    void redisWithPasswordTlsAndAnOwnCertificateAuthority(@TempDir Path folder) throws Exception {
        Path store = folder.resolve("redis.p12");
        assertThat(new ProcessBuilder(Path.of(System.getProperty("java.home"), "bin", "keytool").toString(),
                "-genkeypair", "-alias", "redis", "-keyalg", "RSA", "-dname", "CN=redis", "-ext", "bc:c",
                "-ext", "san=dns:localhost,ip:127.0.0.1", "-storetype", "PKCS12", "-storepass", "changeit",
                "-keystore", store.toString()).inheritIO().start().waitFor()).isZero();
        KeyStore keys = KeyStore.getInstance("PKCS12");
        try (var in = Files.newInputStream(store)) {
            keys.load(in, "changeit".toCharArray());
        }
        Key key = keys.getKey("redis", "changeit".toCharArray());
        String certificate = pem("CERTIFICATE", keys.getCertificate("redis").getEncoded());

        try (GenericContainer<?> redis = new GenericContainer<>("redis:7.4-alpine").withExposedPorts(6380)
                .withCopyToContainer(Transferable.of(certificate, 0644), "/tls/cert.pem")
                .withCopyToContainer(Transferable.of(pem("PRIVATE KEY", key.getEncoded()), 0644), "/tls/key.pem")
                .withCommand("redis-server", "--port", "0", "--tls-port", "6380", "--tls-cert-file", "/tls/cert.pem",
                        "--tls-key-file", "/tls/key.pem", "--tls-auth-clients", "no", "--requirepass", "s3cret=")) {
            redis.start();
            runner.withInitializer(environment(Map.of(
                    "REDIS_HOST", "nowhere.invalid",
                    "SPRING_DATA_REDIS_URL", "rediss://:s3cret%3D@" + redis.getHost() + ":" + redis.getMappedPort(6380)
                            + "/0?ssl_ca_certs=/etc/crewops/redis/ca.pem",
                    "SPRING_DATA_REDIS_SSL_BUNDLE", "redis",
                    "SPRING_DATA_REDIS_TIMEOUT", "5s",
                    "SPRING_SSL_BUNDLE_PEM_REDIS_TRUSTSTORE_CERTIFICATE", certificate))).run(context -> {
                        StringRedisTemplate template = context.getBean(StringRedisTemplate.class);
                        template.opsForValue().set("k", "v");
                        assertThat(template.opsForValue().get("k")).isEqualTo("v");
                    });
        }
    }

    private static String pem(String type, byte[] der) {
        return "-----BEGIN " + type + "-----\n" + Base64.getMimeEncoder(64, "\n".getBytes()).encodeToString(der)
                + "\n-----END " + type + "-----\n";
    }

    private static org.springframework.context.ApplicationContextInitializer<ConfigurableApplicationContext> environment(
            Map<String, Object> variables) {
        return context -> context.getEnvironment().getPropertySources().addFirst(new SystemEnvironmentPropertySource(
                "test-" + StandardEnvironment.SYSTEM_ENVIRONMENT_PROPERTY_SOURCE_NAME, variables));
    }
}
