// Author: Animesh Kumar Dubey
package com.animesh.exam.proctoring;

import com.fasterxml.jackson.annotation.JsonProperty;

/** The groups of measurements a student can allow or refuse one by one. BROWSER is part of a proctored exam. */
public enum ProctorSignal {
    @JsonProperty("browser") BROWSER,
    @JsonProperty("camera") CAMERA,
    @JsonProperty("microphone") MICROPHONE,
    @JsonProperty("keystrokes") KEYSTROKES;

    public String wireName() { return name().toLowerCase(); }
}
