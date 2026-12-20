// Author: Animesh Kumar Dubey
package com.animesh.commerce.events;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.time.Instant;

/**
 * Version 1 of the operational event envelope on the commerce.operational-events topic.
 * Producers are trusted internal systems, so the tenant comes from the event itself.
 * Events with the same correlationKey join the same open case; without one, each event opens a case.
 */
public record OperationalEvent(
        @NotNull @Min(1) @Max(1) Integer schemaVersion,
        @NotBlank @Size(max = 120) String eventId,
        @NotBlank @Size(max = 100) String tenantId,
        @NotBlank @Pattern(regexp = "order|inventory|warehouse|carrier|supplier") String source,
        @NotBlank @Pattern(regexp = "supplier_delay|carrier_outage|warehouse_backlog|inventory_shortage")
        String disruptionType,
        @NotBlank @Size(max = 120) String entityId,
        @NotBlank @Size(max = 4000) String summary,
        @NotNull Instant occurredAt,
        @Size(max = 120) String correlationKey) { }
