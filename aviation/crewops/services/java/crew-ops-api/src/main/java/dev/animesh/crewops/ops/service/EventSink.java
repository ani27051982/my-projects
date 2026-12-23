// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

/** Where crew-ops-api hands an event: the outbox in the running service, Kafka from the relay. */
public interface EventSink {

    void send(String topic, String key, String payload);
}
