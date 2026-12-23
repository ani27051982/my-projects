<!-- Author: Animesh Kumar Dubey -->

# CrewOps Java services

Java 25 and Spring Boot 4.2 services of CrewOps. They share one PostgreSQL database (`crewops`, one
schema per owner), Kafka topics whose JSON Schemas live in [`../../contracts/events`](../../contracts/events),
Redis keys from [`../../contracts/redis-keys.md`](../../contracts/redis-keys.md) and the duty-rule set in
[`../../rules/part117.json`](../../rules/part117.json).

| Module | Port | What it does | Stores |
|---|---|---|---|
| `crewops-common` | – | Rule-set model, `LegalityGuard`, event records, audit hash chain, security helpers | – |
| `crew-ops-api` | 8081 | Console API: risks, scenarios, four-eyes approvals, rule-set and model promotions, audit, SSE | PostgreSQL `ops`, Redis |
| `roster-service` | 8082 | Owns the sandbox roster; applies a change only after the legality guard passes; outbox to Kafka | PostgreSQL `roster`, Redis |
| `notification-service` | 8083 | Messages each affected crew, retries with back-off, tracks acknowledgements | MongoDB `crew_messages` |

The guard runs the 14 shared fixtures in [`../../rules/fixtures`](../../rules/fixtures); the Python rule
checker runs the same files, so both languages must agree on every verdict.

## Build and test

```bash
cd services/java
JAVA_HOME=/path/to/jdk-25 mvn -B verify
```

`verify` runs unit tests (Surefire, `*Test`, jqwik `*Properties`), integration tests (Failsafe, `*IT`)
against PostgreSQL, MongoDB, Redis and Kafka in Testcontainers (Docker must be running), ArchUnit rules,
and fails a module whose JaCoCo line coverage is under 90 %. Reports: `*/target/site/jacoco/index.html`.

## Run locally

Defaults in each `application.yml` point at `localhost`: PostgreSQL `crewops`/`crewops` on 5432, MongoDB on
27017, Redis on 6379, Kafka on 9092, Keycloak realm `crewops` on 8180. Override with environment variables
such as `DB_URL`, `MONGO_URI`, `REDIS_HOST`, `KAFKA_BOOTSTRAP`, `OIDC_ISSUER_URI`, `ROSTER_SERVICE_URL`,
`SERVICE_TOKEN` and `MLFLOW_URL`.

```bash
mvn -pl roster-service -am spring-boot:run
```

## Container images

Build from this folder so the parent POM and `crewops-common` are in the context:

```bash
docker build -f roster-service/Dockerfile -t crewops/roster-service .
```

Images run as user 10001 on `eclipse-temurin:25-jre` with Spring Boot's layered jar. Health:
`/actuator/health/liveness`, `/actuator/health/readiness`; metrics: `/actuator/prometheus`; API docs:
`/swagger-ui.html`.
