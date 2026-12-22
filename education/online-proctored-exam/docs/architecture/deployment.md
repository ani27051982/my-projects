<!-- Author: Animesh Kumar Dubey -->
# Configuration and operation

Installing with Helm is described in [deploy/README.md](../../deploy/README.md).

## Settings

| Service | Variable | Default | Meaning |
|---|---|---|---|
| exam service | `SPRING_PROFILES_ACTIVE` | none, which refuses every call | `prod` for tokens, `local` for identity headers on your own computer |
| | `OIDC_ISSUER_URI` | required with `prod` | Who signs the tokens |
| | `MONGODB_URI` | local | Has to name a replica set |
| | `KAFKA_BOOTSTRAP_SERVERS` | `localhost:19092` | |
| | `AI_RISK_URL` | `http://localhost:8081` | Policy search |
| | `PROCTORING_RETENTION_DAYS` | `30` | Also shown to students in the notice |
| AI risk service | `ENABLE_KAFKA_CONSUMER` | `false` | Scores events from Kafka |
| | `KAFKA_BOOTSTRAP_SERVERS`, `MONGODB_URI`, `MONGODB_DATABASE` | local | |
| | `SIGNAL_RETENTION_DAYS` | `30` | |
| | `MODEL_PATH`, `POLICY_DIR` | in the image | |
| | `QDRANT_URL`, `EMBEDDING_MODEL` | empty | Both are needed for hybrid search |
| web app | `EXAM_API_UPSTREAM` | `http://exam-api:8080` | |
| | `AUTH_MODE` | `local` | `oidc` for a real sign-in. `local` shows a menu of demo users. The Helm chart sets `oidc`. |
| | `OIDC_AUTHORITY`, `OIDC_CLIENT_ID` | empty | Also put into the content security policy |

## What to watch

The rules are in [alerts.yml](../../monitoring/alerts.yml), the dashboards in [monitoring/grafana](../../monitoring/grafana).

| Alert or number | Do this |
|---|---|
| Events wait in the outbox | Is Kafka reachable? Nothing is lost, they are sent when it is back. |
| Events were given up | Look at `last_error` in `outbox_events`. After the cause is gone, set `status` to `PENDING` and `next_attempt_at` to now. |
| Messages in a dead letter topic | Read them, fix the sender, send them again |
| Windows arrive but no signals | The AI worker has stopped. Exams go on, scoring catches up. |
| Slow saves | Look at MongoDB first. Answers are safe in the browser meanwhile. |

## Load

`load/exam_day.js` sends students through a whole exam. On one 4-core computer that also ran MongoDB, Kafka, both services and k6 itself:

| Students at once | Requests a second | Save, 95% within | Failed requests | Events waiting at the end |
|---|---|---|---|---|
| 60 | 149 | 29 ms | 0 of 6,559 | 0 |
| 200 | 431 | 147 ms | 0 of 19,022 | 0 |

This compares versions of the code. It says nothing about the size of a production cluster. Measure that with your own exams, networks and databases.

## Before real students

1. Legal basis, a data protection assessment and an accessibility review
2. A shadow phase in which scores are computed and nobody sees them, then new training and a new fairness study on approved data
3. Passwords and encryption for MongoDB and Kafka, backups with a tried restore
4. Trained reviewers and a time limit for appeals
