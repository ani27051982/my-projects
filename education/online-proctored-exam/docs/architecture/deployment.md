<!-- Author: Animesh Kumar Dubey -->
# Configuration and operation

Installing with Helm is described in [deploy/README.md](../../deploy/README.md).

## Settings

| Service | Variable | Default | Meaning |
|---|---|---|---|
| gateway | `SPRING_PROFILES_ACTIVE` | none, which refuses every call | `prod` for tokens, `local` for identity headers on your own computer |
| | `OIDC_ISSUER_URI`, `OIDC_JWK_SET_URI` | the first is required with `prod` | Who signs the tokens, and where to read the keys when that address can't be reached from the cluster |
| | `EXAM_API_URL`, `WEB_URL` | local | The two services behind it |
| | `LIMIT_ANSWERS_RATE`, `LIMIT_ANSWERS_BURST` | `5`, `20` | For one person, a second and at once. The same for `MEASUREMENTS` (1, 10) and `OTHER` (5, 30) |
| exam service | `SPRING_PROFILES_ACTIVE` | none, which refuses every call | `prod` for tokens, `local` for identity headers on your own computer |
| | `OIDC_ISSUER_URI` | required with `prod` | Who signs the tokens |
| | `MONGODB_URI` | local | Has to name a replica set |
| | `KAFKA_BOOTSTRAP_SERVERS` | `localhost:19092` | |
| | `SPRING_KAFKA_PROPERTIES_SECURITY_PROTOCOL`, `..._SASL_MECHANISM`, `..._SASL_JAAS_CONFIG` | none | `SASL_SSL`, `SCRAM-SHA-512` and the login, see [docker-compose.auth.yml](../../docker-compose.auth.yml) |
| | `EXAM_GUARD_ANSWERS`, `EXAM_GUARD_MEASUREMENTS`, `EXAM_GUARD_OTHER` | `64`, `48`, `32` | Requests in progress up to which each lane is let in |
| | `AI_RISK_URL` | `http://localhost:8081` | Policy search |
| | `PROCTORING_RETENTION_DAYS` | `30` | Also shown to students in the notice |
| AI risk service | `ENABLE_KAFKA_CONSUMER` | `false` | Scores events from Kafka |
| | `KAFKA_BOOTSTRAP_SERVERS`, `MONGODB_URI`, `MONGODB_DATABASE` | local | |
| | `KAFKA_SECURITY_PROTOCOL`, `KAFKA_SASL_USERNAME`, `KAFKA_SASL_PASSWORD`, `KAFKA_CA_FILE` | none | The worker's own login |
| | `SIGNAL_RETENTION_DAYS` | `30` | |
| | `MODEL_PATH`, `POLICY_DIR` | in the image | |
| | `QDRANT_URL` | empty, which keeps the index in memory | Where the policy search keeps its vectors. It always searches by words and by vectors |
| | `EMBEDDING_MODEL` | empty, which hashes words and their parts | Name or folder of a sentence-transformers model. Build the image with `--build-arg EXTRAS=[vector]` for it, give it more memory, and make the model's files reachable. If it can't be loaded, the default is used and the log says so |
| web app | `AUTH_MODE` | `local` | `oidc` for a real sign-in. `local` shows a menu of demo users. The Helm chart sets `oidc`. |
| | `OIDC_AUTHORITY`, `OIDC_CLIENT_ID` | empty | Also put into the content security policy |
| all | `OTEL_EXPORTER_OTLP_ENDPOINT` | none | Where traces and logs go. The Java services also need `OTEL_ENABLED` and `OTEL_LOGS_ENABLED` set to `true`; `TRACE_SAMPLING` is the share of requests that they trace. |

## What to watch

The rules are in [alerts.yml](../../monitoring/alerts.yml), the dashboards in [monitoring/grafana](../../monitoring/grafana).

| Alert or number | Do this |
|---|---|
| `DatabaseServerDown` | Exams go on. Start the stopped MongoDB server soon, because one more would stop everything. |
| `AnswersRefused` | Students have to wait for their saves. Start more copies of the exam service, then look for the slow part. |
| `ServiceBusy` | Lists and measurements are refused to keep room for answers. More copies help. |
| `PeopleOverTheirLimit` | Usually one program in a loop. If students see it too, the limits are too low. |
| `PolicySearchBreakerOpen` | Reviewing goes on without the search. Look at the AI service. |
| Events wait in the outbox | Is Kafka reachable? Nothing is lost, they are sent when it is back. |
| Events were given up | Kafka refused them 12 times; an outage doesn't count. Look at `last_error` in `outbox_events`. After the cause is gone, set `status` to `PENDING`, `attempts` to 0 and `next_attempt_at` to now. |
| Messages in a dead letter topic | Read them, fix the sender, send them again |
| Windows arrive but no signals | The AI worker has stopped. Exams go on, scoring catches up. |
| Slow saves | Look at MongoDB first. Answers are safe in the browser meanwhile. |

## Load

[run_load.py](../../infra/load/run_load.py) sends students with real accounts and tokens through the gateway and looks in MongoDB afterwards. Two runs on one 4-core computer that also ran the databases, Keycloak and the load generator:

| Test | Result |
|---|---|
| Exam day: 60 students, 480 exams | 120 to 124 requests a second. 95% of saves within 128 to 158 ms, of starts within 137 to 196 ms, of submissions within 111 to 157 ms |
| Overload: 180 students while 200 reviewers reload their lists without a pause | 422 to 497 requests a second. 95% of saves within 633 to 739 ms. 30% of the lists and 4% of the answers were told to wait, and every answer was saved in the end |
| Rush: 500 students submit in the same ten seconds | 95% within 14 to 16 ms |

In all three, MongoDB held every exam, every accepted answer and exactly one event for each, and Kafka had received all of them.

This compares versions of the code. It says nothing about the size of a production cluster. Measure that with your own exams, networks and databases.

## Failure tests

[run_faults.py](../../infra/faults/run_faults.py) breaks one thing at a time while ten students write and save every second:

| Broken | What happened |
|---|---|
| Main MongoDB server killed, one of three | Saves waited ten seconds at most, then went on. None was sent twice or lost |
| Kafka cut off for more than three minutes | 2,190 saves, none delayed. More than 100 events waited in the outbox and all arrived afterwards |
| AI service stopped | Exams went on. The measurements were scored after the restart |
| Policy search cut off | Reviewers heard at once that it isn't available, the review list worked, and the search came back by itself |

The matching alert reached the mailbox every time.

## Before real students

1. Legal basis, a data protection assessment and an accessibility review
2. A shadow phase in which scores are computed and nobody sees them, then new training and a new fairness study on approved data
3. Encryption for MongoDB and Kafka, a password for MongoDB, three servers of each, backups with a tried restore
4. Trained reviewers and a time limit for appeals
