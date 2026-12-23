// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.domain;

import java.util.List;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.NotNull;

import dev.animesh.crewops.common.events.Change;

/** Body of POST /rosters/apply and /rosters/check (roster-api.md). */
public record ApplyRequest(@NotBlank String optionId,
                           String scenarioId,
                           @NotNull Long expectedVersion,
                           String approvedBy,
                           @NotEmpty List<Change> changes) {

    public List<RosterChange> rosterChanges() {
        return changes.stream().map(RosterChange::from).toList();
    }
}
