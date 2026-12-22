// Author: Animesh Kumar Dubey
package com.animesh.exam.proctoring;

import java.util.List;

/** What a student reads before choosing. Change the version whenever the meaning changes. */
public record ProctoringNotice(String version, int retentionDays, List<Section> sections) {
    public record Section(String title, String text) { }

    static ProctoringNotice current(int retentionDays) {
        return new ProctoringNotice("2026-12", retentionDays, List.of(
                new Section("What this exam always notes",
                        "How often and how long this page is out of view, when you leave full screen, when text is pasted "
                                + "into an answer, and when your connection drops."),
                new Section("What you choose",
                        "Camera, microphone and typing rhythm are three separate choices. You can say no to any of them, "
                                + "or stop them during the exam. Saying no never blocks the exam and is not held against you."),
                new Section("What stays on your device",
                        "Your camera picture, your sound and the keys you press are read on your device and never sent. "
                                + "Only numbers leave it, such as the seconds without a face in view."),
                new Section("What the numbers are for",
                        "A computer model may ask a person to look at an attempt. It can't fail you, and it can be wrong. "
                                + "Only a reviewer decides, with a written reason that you can read and appeal."),
                new Section("How long it is kept",
                        "The numbers are deleted after " + retentionDays + " days, or " + retentionDays
                                + " days after a review is settled.")));
    }
}
