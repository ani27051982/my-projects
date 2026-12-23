<!-- Author: Animesh Kumar Dubey -->

# Contracts

Every Kafka topic has a JSON Schema in [`events/`](events), named after the topic. Java and Python
both validate their fixtures against these files in CI, so a field cannot drift in one language only.

| File | What it pins down |
|---|---|
| [`events/*.json`](events) | One schema per topic; topic name = file name |
| [`redis-keys.md`](redis-keys.md) | Every Redis key, its JSON value, writer, readers and TTL |
| [`database.sql`](database.sql) | Tables and which service owns each schema |
| [`roster-api.md`](roster-api.md) | The roster-service REST API that crew-ops-api calls |
