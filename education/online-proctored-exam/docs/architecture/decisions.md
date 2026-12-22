<!-- Author: Animesh Kumar Dubey -->
# Decisions

Each one says what was chosen, why, and what it costs.

## 1. One Java service for exams, one Python service for AI

Exam state needs transactions and strict rules, the model needs the Python ecosystem. A failure or a slow model must never stop a student from saving. **Cost:** two languages, two images. Exams, attempts, marking and reviews stay in one service, because nothing yet justifies splitting them.

## 2. MongoDB as a replica set, one document for each attempt

An attempt is read and written as a whole, and answers are changed in place. Transactions need a replica set, even with a single member. **Cost:** concurrent transactions on one document abort and have to be run again. Start without sharding and shard only when measurements ask for it.

## 3. Transactional outbox instead of sending to Kafka directly

Sending after the commit loses events when the service dies in between. Sending before it announces things that never happened. **Cost:** a relay to run, delivery at least once, and consumers that have to cope with repeats.

## 4. Measure on the student's device and send numbers, not video

Video of people at home is the most sensitive data in the whole system. It has to be protected, paid for and one day leaked. The numbers are enough to ask a person to look. **Cost:** a reviewer can't watch what happened, and a student who controls the browser can falsify the numbers. An organisation that must keep evidence would need a media service of its own, which the target design shows.

## 5. Consent for each signal, and a full exam without any

A choice that costs the exam isn't a choice. Declined signals count zero, and the reviewer sees that they were off. **Cost:** fewer signals for some students.

## 6. An additive model rather than the strongest one

Gradient boosting ranks better on the same data (AUPRC 0.76 against 0.68). Its reasons would be estimates, and a student can't appeal an estimate. The additive model's reasons are exact, and its curves can be read and argued with. **Cost:** it finds fewer violations.

## 7. A model may open a case and nothing else

A person decides, in writing, and a different person settles an appeal. Proctoring never changes a mark. **Cost:** reviewers' time. The threshold is set by how many honest students would be flagged, not by how many violations are caught.

## 8. Passages, not generated answers

Policy search shows the policy text and where it stands. A generated answer about a student's case could be wrong with confidence. **Cost:** the reviewer reads a paragraph.

## 9. Signed tokens in production, headers only on your own computer

With the `prod` profile, tenant, user and role come only from the token, and the same headers from a client are dropped. With no profile at all, every call is refused. If `prod` and `local` are both on by mistake, `prod` wins. **Cost:** a sign-in service is needed even for a small installation.

## 10. No cache

The original design has Redis. Measured saves take a few milliseconds without it, and a cache would add a second place where an exam could be out of date. Add one when a measurement shows the need, and never for answers, submissions or decisions.
