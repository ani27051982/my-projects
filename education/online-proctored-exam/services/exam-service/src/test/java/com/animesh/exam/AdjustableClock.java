// Author: Animesh Kumar Dubey
package com.animesh.exam;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;

/** Real time plus a shift, so that a test can move to the end of an exam without waiting for it. */
public class AdjustableClock extends Clock {
    private volatile Duration shift = Duration.ZERO;

    public void advance(Duration step) { shift = shift.plus(step); }

    @Override
    public Instant instant() { return Instant.now().plus(shift); }

    @Override
    public ZoneId getZone() { return ZoneOffset.UTC; }

    @Override
    public Clock withZone(ZoneId zone) { return this; }
}
