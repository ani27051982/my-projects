<!-- Author: Animesh Kumar Dubey -->
# System design

This page describes what runs today. The [API and event contracts](../api-contracts.md) hold every field.

![Services](hld.png)

## Who does what

- **Gateway** (Java 21, Spring Cloud Gateway): the only way in. It checks the token, gives each person an allowance, puts a trace id on every answer, and passes `/api/v1` to the exam service and everything else to the web app. The services' own endpoints can't be reached from outside.
- **Web app** (React, served by nginx): the student, instructor and reviewer workspaces, and all measuring.
- **Exam service** (Java 21, Spring Boot 4.2): the only writer of exams, attempts, marks, consent and reviews. It also runs two jobs: the outbox relay and the job that closes attempts whose time is over.
- **AI risk service** (Python, FastAPI): scores sessions and searches policies. It can't change an attempt, a mark or a review.
- **MongoDB** (replica set) and **Kafka** (Redpanda on your own computer).

![Components](lld-components.png)

## Question banks and papers

An exam has its own questions, draws a number of questions from question banks, or both. All questions of a bank that an exam draws from have to be worth the same points, so every paper is worth the same. Publishing copies the banks' questions into the exam. When a student starts, `PaperMaker` chooses the questions and, if the instructor asked for it, mixes them and their options. The paper is stored with the attempt, so a refresh or another computer shows the same one.

![From a question bank to a paper](lld-question-bank-sequence.png)

## An attempt

1. **Start.** The student sends an `Idempotency-Key`. If an attempt is already open, that one comes back, so a refresh or a second tab continues the same exam and never restarts the timer. The deadline is set on the server from the exam's length and any extra time. Extra time that is given while the attempt is open moves it back; nothing moves it forward. At zero the browser asks once more before it submits.
2. **Save.** The browser sends each answer with a `sequence` that has to go up. MongoDB changes the document only if the stored sequence is lower, so a delayed save can't replace a newer answer. The same save sent twice is a success. Answers are checked against the published question first. When a question was also answered on another computer or in another tab, the answer on the server stays. The page keeps the other text and lets the student exchange the two with one press.
3. **Lost connection.** The browser keeps unsaved text for the session, retries, and shows whether it is saved.
4. **Submit.** The student submits, or the server does it a few seconds after the deadline with what was saved. Multiple choice is marked at once, text waits for an instructor.

Two starts or two saves can collide inside MongoDB transactions. `TransactionRetry` runs the loser again from outside the transaction, so a student sees success or a clear conflict and never a server error.

## When too much arrives

Two things protect the exam service, and both know three lanes: answers, measurements, everything else.

- **Limits for each person** in the gateway stop one broken script from using up everybody's room. They count people and not internet addresses, because a whole campus can share one address. Each copy of the gateway counts for itself, in memory, so with three copies a person can get up to three times as much.
- **A thread for new connections** in the gateway. Otherwise the threads that work on requests also let people in, and with much to do a student's first request, the start of the exam, waited longest. In the overload test on a slowed computer 95% of the starts took up to 9.1 seconds before and 1.1 seconds now.
- **The priority guard** at the front of the exam service counts the requests in progress. Lists and searches are refused first, then measurements, and answers last. In the overload test, with three times the students and 200 reviewers who never stop reloading, 30% of the lists and 4% of the answers were told to wait. Every answer was saved in the end.

![A busy minute](lld-overload-sequence.png)

Policy search has a circuit breaker of its own. After five failures in ten calls the exam service stops asking for 30 seconds, and reviewers hear at once that the search isn't available. A saga isn't needed anywhere, because one MongoDB transaction covers each change.

## Data

![Collections, events and lanes](lld-data-model.png)

## Events

A change and its event are written in one transaction, in `outbox_events`. The relay marks up to 100 due events with its own token, sends them, and waits for the broker. If it dies, the lease ends after 60 seconds and another copy sends them. While Kafka can't be reached or refuses the service's login, events wait and are tried again every 30 seconds, for as long as it takes. An event that Kafka refuses is retried with growing pauses and set aside after 12 tries.

Delivery is therefore at least once. The AI worker gives a repeated event the same signal ID and stores it once. The review listener keeps the highest signal of an attempt, one that asks for a review before any other, and opens at most one case, whatever arrives and in whichever order. Unreadable messages go to a dead letter topic at once, so they don't hold up the next ones.

## Proctoring

![Proctoring](proctoring-flow.png)

Every 15 seconds the browser sends one window of numbers: seconds without a face, with several faces, looking away, in poor light, with a voice, and counts such as pastes and page losses. Pictures, sound and typed keys never leave the device.

- **Choice.** Camera, microphone and typing rhythm are three separate choices. The server drops the numbers of a signal that was declined, withdrawn or switched off by an accommodation, whatever the browser sent. This also works during the exam: the answer to every window says what may still be measured, and the browser stops the rest.
- **Calibration.** Looking away is measured against the student's own normal position, and typing against the student's own first minutes.
- **Limits.** The browser belongs to the student, so its numbers are hints and not proof. The server refuses values that can't be true, such as more measured time than has passed.
- **One page.** Windows are numbered for each attempt and not for each page. When an exam is open on two pages at once, one window of the two is kept, and the page in the background counts as left. Answers are not affected.
- **Retention.** Windows, sessions and signals carry a deletion time of 30 days. An open case or appeal removes it, a decision sets it again.

## Risk score

The model is additive: one small curve for each feature, added up. No curve ever goes down, so more of a risk never lowers the score, and what each feature added is exact. A reading that wasn't made, or was made in poor light, counts zero. It is trained in PyTorch and served as NumPy lookup tables.

Training stops with an error if the candidate misses the release gate: it has to beat hand-written rules, be calibrated, flag few honest sessions and keep the gap between groups small. The numbers, the groups and the known blind spots are in the [model card](../../models/MODEL_CARD.md). **All of it is synthetic data.** It shows that the method works, not how accurate it would be with real students.

A score above the threshold opens a review case. Nothing else happens.

## Review and appeal

The reviewer sees the score, the reasons, what to keep in mind, a timeline of every window, and passages from the exam policies. The words of a reason state what was really measured. The model itself takes rates over five minutes at least, so that one early event is not a high rate. A case can open during the exam, but it can be decided only after the attempt was submitted. A decision needs a written reason, which the student can read. After an outcome other than "no action" the student can appeal, and a different reviewer has to settle it. No outcome changes a mark.

## Policy search

Six example policies ship with the project. Every search runs twice, with BM25 for the exact words and with vectors for similar wording, and merges both rankings. By default the vectors come from hashed words and stay in memory. `QDRANT_URL` moves them to Qdrant and `EMBEDDING_MODEL` takes them from a language model. The search returns passages with their source and never writes an answer of its own, and it stays silent when nothing fits.

## When something is down

| Down | What still works |
|---|---|
| AI risk service | The whole exam. Measurements wait in Kafka and are scored later. Policy search says that it isn't available. |
| Kafka | The whole exam. Events wait in the outbox, however long it takes. |
| One MongoDB server | Everything. When it was the main one, saves wait about ten seconds until another takes over. |
| All of MongoDB | Nothing can be saved. The browser keeps the text and retries. The service reports that it isn't ready. |
| The student's connection | Typing goes on. Answers and measurements are sent afterwards. |

The [failure tests](../../infra/faults/run_faults.py) break each of these on the running platform while ten students keep writing. They pass only when no answer is lost and the right alert reached the mailbox.

## Watching it

Every service sends its traces and logs to an OpenTelemetry Collector, which removes tokens and passes them to Jaeger and Loki. Prometheus reads the metrics and Alertmanager sends the alerts. Grafana shows all of it. Log lines carry IDs of attempts and never the name of a student.
