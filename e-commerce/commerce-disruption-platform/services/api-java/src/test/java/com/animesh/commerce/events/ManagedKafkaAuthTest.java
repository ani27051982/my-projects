// Author: Animesh Kumar Dubey
package com.animesh.commerce.events;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;

import org.junit.jupiter.api.Test;

/** The cloud Helm values name these classes in the Kafka SASL settings, so the image must ship them. */
class ManagedKafkaAuthTest {
    @Test
    void amazonMskIamClassesAreOnTheClasspath() {
        assertDoesNotThrow(() -> Class.forName("software.amazon.msk.auth.iam.IAMLoginModule"));
        assertDoesNotThrow(() -> Class.forName("software.amazon.msk.auth.iam.IAMClientCallbackHandler"));
    }

    @Test
    void googleManagedKafkaLoginHandlerIsOnTheClasspath() {
        assertDoesNotThrow(() -> Class.forName("com.google.cloud.hosted.kafka.auth.GcpLoginCallbackHandler"));
    }
}
