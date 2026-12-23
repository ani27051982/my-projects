<!-- Author: Animesh Kumar Dubey -->

# Redis keys

| Key | Value (JSON) | Writer | Readers | TTL |
|---|---|---|---|---|
| `risk:latest` | run id as a plain string | risk-engine | crew-ops-api | 2 h |
| `risk:board:{runId}` | `{"run_id", "generated_at", "threshold", "items": [risk item as in risk.items.v1]}` | risk-engine | crew-ops-api | 2 h |
| `risk:forecast:{runId}` | the delay.forecast.v1 payload the run scored (departed legs pinned to their actual delays) | risk-engine | recovery-solver | 2 h |
| `crew:duty:{crewId}` | `{"crew_id", "fdp_hours_168h", "flight_hours_672h", "last_release", "roster_version"}` | roster-service | recovery-solver, crew-ops-api | 24 h |
| `notam:parsed:{sha256}` | parsed NOTAM as in notam.parsed.v1 without event fields | notam-service | notam-service | 7 days |
| `idem:{key}` | decision id | crew-ops-api | crew-ops-api | 24 h |
| `lock:solve:{clusterId}` | random token | recovery-solver | recovery-solver | 90 s |

Every TTL gets up to 10% random jitter. The hash for NOTAMs is SHA-256 of the normalised text,
the prompt version and the model id.
