<!-- Author: Animesh Kumar Dubey -->

# Low-Level Design

> Everything on this page is built and tested. The cloud setup for AWS, Azure and GCP is written and checked in CI but has never been applied to a real cloud account; see the [cloud deployment guide](07-cloud-deployment.md).

## Components

![Classes and modules by layer, and what each calls](architecture/lld-components.png)

## One investigation, from sign-in to decision

![Sequence from sign-in through an investigation to a decision](architecture/lld-investigation-sequence.png)

The investigation id is also the id of the LangGraph thread. A worker takes a lock on it in PostgreSQL, so two workers never run the same one, and continues from the last checkpoint when there is one. The live stream reads new steps from the database, so any copy of the API can serve it, and a browser that reconnects gets what it missed.

## Replacing a knowledge document

![Saga across PostgreSQL and Qdrant](architecture/lld-knowledge-saga-sequence.png)

## Event intake

![Validation, triage behind a breaker, exactly-once handling and the dead-letter topic](architecture/lld-event-intake-sequence.png)

## How the agents talk to each other

![Rounds of the agent conversation, the review, the single revision and the limits](architecture/lld-agent-conversation.png)

See [Agent collaboration](06-agent-collaboration.md) for the message format and rules.

## Tables, search points and topics

![PostgreSQL tables, Qdrant points and Kafka topics](architecture/lld-data-model.png)

## Public API

All calls go through the gateway and need a token with a tenant.

| Method and path | Purpose | Who |
|---|---|---|
| `POST /api/v1/cases` | Open a case, with an optional `Idempotency-Key` | `OPS_ANALYST`, `INCIDENT_COMMANDER` |
| `GET /api/v1/cases`, `GET /api/v1/cases/{id}` | Cases of the caller's tenant, newest first | Analysts, commanders, approvers |
| `GET /api/v1/cases/{id}/events` | The case's timeline, with the triage of each event | Analysts, commanders, approvers |
| `POST /api/v1/cases/{id}/investigations` | Start an investigation; answers 202 with its id | `OPS_ANALYST`, `INCIDENT_COMMANDER` |
| `GET /api/v1/cases/{id}/investigations/{investigationId}` | Status and stored result | Analysts, commanders, approvers |
| `GET` the same address with `/stream` | Live steps (server-sent events) | Analysts, commanders, approvers |
| `POST /api/v1/cases/{id}/approvals` | Approve or reject, naming the investigation that was read | `APPROVER`, never the person who opened the case |
| `POST /api/v1/cases/{id}/outcome` | What really happened; closes the case | `OPS_ANALYST`, `INCIDENT_COMMANDER` |
| `POST /api/v1/knowledge/documents` | Upload or replace a document; answers 202 with `PENDING` | `KNOWLEDGE_EDITOR`, `INCIDENT_COMMANDER` |
| `GET /api/v1/knowledge/documents` | Documents with their versions and states | The same, and `OPS_ANALYST` |

Java calls these private addresses of the agent service with its own token: `POST /internal/v1/events/assess`, `/knowledge/documents`, `/knowledge/activate` and `/knowledge/remove`. `/risk/score`, `/forecasts` and `/simulations` offer the same functions that the agents use as tools.

## Error answers

Errors have a stable code and a safe message, for example `INVALID_REQUEST`, `CASE_NOT_FOUND`, `IDEMPOTENCY_KEY_REUSED`, `INVESTIGATION_RUNNING`, `NEWER_INVESTIGATION_EXISTS`, `MAKER_CHECKER_SEPARATION_REQUIRED`, `POLICY_CHECK_FAILED` (with the reasons) and `TEMPORARILY_UNAVAILABLE`. The gateway answers `413` to a body over 64 KB and `411` to one without a `Content-Length`. Every answer carries `X-Trace-Id`, which finds the request in Jaeger and Loki. A case of another tenant looks the same as one that does not exist.

## Investigation messages

A request that the agents can never read, such as one with a list or an empty value among the attributes, is refused by the API with `INVALID_REQUEST`. When one reaches the worker anyway, it goes to the dead letters and the investigation ends at once as `FAILED` with the same code.

## Limits

| Call | Time limit | Tries | Breaker opens | At once |
|---|---|---|---|---|
| Gateway to API | 10 s; the live stream has none | Reads 2 more, writes none | Half of 20 calls failed, for 10 s | 150 |
| Triage | 5 s | None; the event is stored without it | Half of 20 calls failed, for 30 s | 10 |
| Knowledge index | 30 s | 8, further apart each time | Half of 10 calls failed, for 60 s | 3 |
| Model call | 30 s | Once more, on the second model | In the agents, per model | |
| One agent step | 60 s | None; the step becomes a gap | | 3 specialists |
| One investigation | 10 min | The analyst can start again | | 2 per worker |

Per address 500 requests a second, per person 20, per company 5 investigations a minute and 200,000 model tokens an hour. The limit for investigations is a full store of five that fills up by one every 12 seconds, so a company that has been quiet can start ten in its first minute. The [end-to-end check](../infra/e2e/check_platform.py) sees that it refuses too many at once. The [load test](../infra/load/run_load.py) lifts the limits per company.

## Retrieval

1. A document is split into pieces of at most 1,000 characters, which overlap by 150. They are embedded and stored with tenant, source, version and category. The id of a piece comes from its text, so indexing it again changes nothing. A document that was indexed before pieces existed keeps showing only its first 1,500 characters until it is uploaded again. New points are not in use yet.
2. Activation switches the new version on, then removes the old one. For a moment a search can find both.
3. A search always filters by tenant, category and "in use", takes more candidates than needed, and the reranker puts the best first.
4. The agents see each piece as quoted evidence with an id. A finding or option that cites an id nobody retrieved, or nothing at all, is dropped.

[Back to the project](../README.md)
