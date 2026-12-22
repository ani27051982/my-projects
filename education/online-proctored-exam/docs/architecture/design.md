<!-- Author: Animesh Kumar Dubey -->
# System design

This page describes what runs today. The [API and event contracts](../api-contracts.md) hold every field.

![Services](hld.png)

## Who does what

- **Web app** (React, served by nginx): the student, instructor and reviewer workspaces, and all measuring. nginx forwards `/api/v1` and nothing else, so the services' own endpoints can't be reached from outside.
- **Exam service** (Java 21, Spring Boot): the only writer of exams, attempts, marks, consent and reviews. It also runs two jobs: the outbox relay and the job that closes attempts whose time is over.
- **AI risk service** (Python, FastAPI): scores sessions and searches policies. It can't change an attempt, a mark or a review.
- **MongoDB** (replica set) and **Kafka** (Redpanda on your own computer).

## An attempt

1. **Start.** The student sends an `Idempotency-Key`. If an attempt is already open, that one comes back, so a refresh or a second tab continues the same exam and never restarts the timer. The deadline is fixed on the server from the exam's length and any extra time.
2. **Save.** The browser sends each answer with a `sequence` that has to go up. MongoDB changes the document only if the stored sequence is lower, so a delayed save can't replace a newer answer. The same save sent twice is a success. Answers are checked against the published question first.
3. **Lost connection.** The browser keeps unsaved text for the session, retries, and shows whether it is saved.
4. **Submit.** The student submits, or the server does it a few seconds after the deadline with what was saved. Multiple choice is marked at once, text waits for an instructor.

Two starts or two saves can collide inside MongoDB transactions. `TransactionRetry` runs the loser again from outside the transaction, so a student sees success or a clear conflict and never a server error.

## Events

A change and its event are written in one transaction, in `outbox_events`. The relay marks up to 100 due events with its own token, sends them, and waits for the broker. If it dies, the lease ends after 60 seconds and another copy sends them. Failed events are retried with growing pauses and set aside after 12 tries.

Delivery is therefore at least once. The AI worker gives a repeated event the same signal ID and stores it once. The review listener keeps the highest signal of an attempt and opens at most one case, whatever arrives and in whichever order. Unreadable messages go to a dead letter topic at once, so they don't hold up the next ones.

## Proctoring

![Proctoring](proctoring-flow.png)

Every 15 seconds the browser sends one window of numbers: seconds without a face, with several faces, looking away, in poor light, with a voice, and counts such as pastes and page losses. Pictures, sound and typed keys never leave the device.

- **Choice.** Camera, microphone and typing rhythm are three separate choices. The server drops the numbers of a signal that was declined, withdrawn or switched off by an accommodation, whatever the browser sent.
- **Calibration.** Looking away is measured against the student's own normal position, and typing against the student's own first minutes.
- **Limits.** The browser belongs to the student, so its numbers are hints and not proof. The server refuses values that can't be true, such as more measured time than has passed.
- **Retention.** Windows, sessions and signals carry a deletion time of 30 days. An open case or appeal removes it, a decision sets it again.

## Risk score

The model is additive: one small curve for each feature, added up. No curve ever goes down, so more of a risk never lowers the score, and what each feature added is exact. A reading that wasn't made, or was made in poor light, counts zero. It is trained in PyTorch and served as NumPy lookup tables.

Training stops with an error if the candidate misses the release gate: it has to beat hand-written rules, be calibrated, flag few honest sessions and keep the gap between groups small. The numbers, the groups and the known blind spots are in the [model card](../../models/MODEL_CARD.md). **All of it is synthetic data.** It shows that the method works, not how accurate it would be with real students.

A score above the threshold opens a review case. Nothing else happens.

## Review and appeal

The reviewer sees the score, the reasons, what to keep in mind, a timeline of every window, and passages from the exam policies. A decision needs a written reason, which the student can read. After an outcome other than "no action" the student can appeal, and a different reviewer has to settle it. No outcome changes a mark.

## Policy search

Six example policies ship with the project. Search uses BM25 by default. With Qdrant and an embedding model it combines both rankings. It returns passages with their source and never writes an answer of its own, and it stays silent when nothing fits.

## When something is down

| Down | What still works |
|---|---|
| AI risk service | The whole exam. Measurements wait in Kafka and are scored later. Policy search says that it isn't available. |
| Kafka | The whole exam. Events wait in the outbox. |
| MongoDB | Nothing can be saved. The browser keeps the text and retries. The service reports that it isn't ready. |
| The student's connection | Typing goes on. Answers and measurements are sent afterwards. |
