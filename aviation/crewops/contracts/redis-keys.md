<!-- Author: Animesh Kumar Dubey -->

# Redis keys

| Key | Value (JSON) | Writer | Readers | TTL |
|---|---|---|---|---|
| `risk:latest` | run id as a plain string | risk-engine | crew-ops-api | 2 h |
| `risk:board:{runId}` | `{"run_id", "generated_at", "threshold", "items": [risk item as in risk.items.v1]}` | risk-engine | crew-ops-api | 2 h |
| `risk:forecast:{runId}` | the delay.forecast.v1 payload the run scored (departed legs pinned to their actual delays) | risk-engine | recovery-solver | 2 h |
| `crew:duty:{crewId}` | `{"crew_id", "fdp_hours_168h", "flight_hours_672h", "last_release", "roster_version"}` | roster-service | roster-service (`GET /crews/{crewId}/duty`) | 24 h |
| `notam:parsed:{sha256}` | parsed NOTAM as in notam.parsed.v1 without event fields | notam-service | notam-service | 7 days |
| `idem:{key}` | decision id | crew-ops-api | crew-ops-api | 24 h |
| `idem:recovery-solver:{eventId}` | set once the request with that event id was answered | recovery-solver | recovery-solver | 24 h |
| `idem:http:{scope}:{sha256}` | the first answer to a request with an Idempotency-Key | Python services | Python services | 24 h |
| `request_rate_limiter.{routeId}.{subject}.*` | tokens left and time of the last request (plain values) | api-gateway | api-gateway | seconds |
| `lock:solve:{clusterId}` | random token | recovery-solver | recovery-solver | 90 s |

The keys `risk:*`, `crew:duty:*`, `notam:parsed:*` and `idem:{key}` live up to 10% longer at random, so that they do not
all expire together. The other TTLs are as they stand: `idem:recovery-solver:*`, `idem:http:*`, `lock:solve:*` and the
gateway's rate limits. The hash for NOTAMs is SHA-256 of the normalised text,
the prompt version and the model id.
