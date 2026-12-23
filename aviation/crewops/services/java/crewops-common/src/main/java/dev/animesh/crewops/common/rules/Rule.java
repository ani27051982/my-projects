// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.rules;

import java.time.LocalTime;
import java.util.List;

/**
 * One rule of a duty-rule set. The JSON {@code type} field selects the variant.
 */
public sealed interface Rule
        permits Rule.FdpMaxTable, Rule.FlightTimeMaxTable, Rule.MinRest, Rule.CumulativeFdp, Rule.CumulativeFlightTime {

    String code();

    /** A report-time band, inclusive at both ends with minute precision. */
    record FdpBand(LocalTime from, LocalTime to, List<Double> hours) {
        public FdpBand {
            hours = List.copyOf(hours);
        }

        public boolean contains(LocalTime t) {
            return !t.isBefore(from) && !t.isAfter(to);
        }

        /** Limit in hours for the given segment count; counts above the last column use the last column. */
        public double limitFor(int segments) {
            int column = Math.min(Math.max(segments, 1), hours.size());
            return hours.get(column - 1);
        }
    }

    record FlightTimeBand(LocalTime from, LocalTime to, double hours) {
        public boolean contains(LocalTime t) {
            return !t.isBefore(from) && !t.isAfter(to);
        }
    }

    record FdpMaxTable(String code, List<FdpBand> bands) implements Rule {
        public FdpMaxTable {
            bands = List.copyOf(bands);
        }
    }

    record FlightTimeMaxTable(String code, List<FlightTimeBand> bands) implements Rule {
        public FlightTimeMaxTable {
            bands = List.copyOf(bands);
        }
    }

    record MinRest(String code, double hours) implements Rule {
    }

    record CumulativeFdp(String code, double windowHours, double maxHours) implements Rule {
    }

    record CumulativeFlightTime(String code, double windowHours, double maxHours) implements Rule {
    }
}
