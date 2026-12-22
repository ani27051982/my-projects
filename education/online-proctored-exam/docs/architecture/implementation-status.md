<!-- Author: Animesh Kumar Dubey -->
# Implementation status

## Built and tested

| Area | What it does | How it was checked |
|---|---|---|
| Exams | Draft, publish, two question types, attempts allowed, extra time | Java tests, browser journey |
| Attempts | Server clock, resume, ordered autosave, automatic close | Java tests with 20 saves and 8 starts at once, load test |
| Marking | Automatic for choices, by hand for text, result page | Java tests, browser journey |
| Proctoring | Consent per signal, withdrawal, face, gaze, light, voice, typing, page and paste measuring | Browser tests with a fake camera; the face model ran in Chromium on one public sample picture |
| Risk model | Trained additive model, exact reasons, calibration, fairness gate, model card | Python tests, 24,000 synthetic test sessions |
| Reviews | Queue, case page, decision, appeal by a second person | Java tests, browser journey, end-to-end check |
| Policy search | BM25, optional Qdrant hybrid | Python tests; 32 own questions |
| Sign-in | Keycloak with PKCE, roles and tenant from the token | A browser signing in as five users, and calls with missing, forged and wrong tokens |
| Events | Transactional outbox, leases, retries, dead letters | Tests against real MongoDB and Kafka |
| Monitoring | Metrics, alerts, two Grafana dashboards | Every panel returned data; two alerts were made to fire |
| Kubernetes | Helm chart with network policies | Installed in a k3s cluster; blocked and allowed paths were tried |

## Limits to know

- **The model has only seen synthetic data.** It needs real, approved and reviewed sessions, and a new fairness study, before it may influence anything about a real student. On synthetic data it finds about half of the violations and misses most notes kept off screen and most help by phone.
- **Skin tone and disability groups are simulated.** They show how the check works, not that the face model is fair. That needs a study with consenting people.
- **A determined student can lie to their own browser.** Measurements are hints for a person, not proof.
- **Nobody checks who sits the exam.** There is no identity check at the start.
- **Load:** 200 students at once on one 4-core computer that also ran the databases. This is no capacity figure for production.

## Not built

- Live video, recordings and a media server. This is a choice, see [decision 4](decisions.md).
- A locked-down browser or an app that controls the computer
- Question banks, random question order, exam dates and eligibility rules
- SASL and TLS settings for Kafka, rate limits, tracing
- Spark jobs in [data-platform](../../data-platform/README.md) are written and their logic is tested, but they have not run on Databricks
- Embedding search with a downloaded model is written but was only tested with a stand-in model
