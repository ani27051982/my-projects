<!-- Author: Animesh Kumar Dubey -->
# Implementation status

## Built and tested

| Area | What it does | How it was checked |
|---|---|---|
| Exams | Draft, publish, two question types, attempts allowed, extra time, opening dates | Java tests, browser journey |
| Question banks | A different paper for every student, worth the same points; mixed questions and options | Java tests, browser journey, end-to-end check |
| Attempts | Server clock, resume, ordered autosave, automatic close | Java tests with 20 saves and 8 starts at once, load test |
| Marking | Automatic for choices, by hand for text, result page | Java tests, browser journey |
| Proctoring | Consent per signal, withdrawal, face, gaze, light, voice, typing, page and paste measuring | Browser tests with a fake camera; the face model ran in Chromium on one public sample picture |
| Risk model | Trained additive model, exact reasons, calibration, fairness gate, model card | Python tests, 24,000 synthetic test sessions |
| Reviews | Queue, case page, decision, appeal by a second person | Java tests, browser journey, end-to-end check |
| Policy search | BM25 and vectors, merged; the index in memory or in Qdrant | Python tests; 32 own questions |
| Sign-in | Keycloak with PKCE, roles and tenant from the token | A browser signing in as five users, and calls with missing, forged and wrong tokens |
| Gateway | Token check, limits for each person, one address for app and API | Java tests, end-to-end check with and without Keycloak |
| Overload | Priority guard with three lanes, breaker around policy search | Java tests, load tests with real sign-in |
| Events | Transactional outbox, leases, retries, dead letters, a Kafka login for each service | Tests against real MongoDB and Kafka |
| Failures | MongoDB server, Kafka, AI service or policy search gone | Failure tests on the running platform, each with its alert |
| Monitoring | Metrics, traces, central logs, 14 alerts, two Grafana dashboards | Every panel returned data; the failure tests made alerts fire and reach a mailbox; the others have unit tests |
| Security scan | A software list and a scan of every image | CI fails on a high or critical weakness that has a fix |
| Kubernetes | Helm chart with the Gateway API and network policies | CI installs it in a kind cluster, calls it from outside and tries the blocked paths |

## Limits to know

- **The model has only seen synthetic data.** It needs real, approved and reviewed sessions, and a new fairness study, before it may influence anything about a real student. On synthetic data it finds about half of the violations and misses most notes kept off screen and most help by phone.
- **Skin tone and disability groups are simulated.** They show how the check works, not that the face model is fair. That needs a study with consenting people.
- **A determined student can lie to their own browser.** Measurements are hints for a person, not proof.
- **Nobody checks who sits the exam.** There is no identity check at the start.
- **Load:** 180 students and 200 reviewers at once on one 4-core computer that also ran the databases. This is no capacity figure for production.

## Not built

- Live video, recordings and a media server. This is a choice, see [decision 4](decisions.md).
- An identity check at the start. It needs a provider that may handle identity documents, and a contract with it.
- A locked-down browser. A web page can't control the computer, so this would be a separate desktop program for each operating system.
- Training and a fairness study with real students. Both need people who agreed to it.
- Rules about who may take which exam. Every student of a tenant sees its published exams.
- Spark jobs in [data-platform](../../data-platform/README.md) are written and their logic is tested, but they have not run on Databricks
- Embedding search with a downloaded model is written but was only tested with a stand-in model
