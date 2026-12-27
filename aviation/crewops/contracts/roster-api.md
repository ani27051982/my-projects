<!-- Author: Animesh Kumar Dubey -->

# roster-service API

Internal: only crew-ops-api calls it (no gateway route). Every call carries a Keycloak JWT with realm role
`scheduler` (reads also accept `controller` and `viewer`). crew-ops-api gets that token with the OAuth2
client-credentials grant for the service account of client `crew-ops-api`; in Kubernetes the client
authenticates with its projected service account token as a JWT client assertion (Keycloak 26.6), so no
shared secret exists. The old `X-Service-Token` header is accepted only when roster-service runs with
`SERVICE_TOKEN_ENABLED=true` (local Compose).

`POST /rosters/apply` (header `Idempotency-Key: <option_id>` optional)

```json
{"option_id": "opt-1", "scenario_id": "sc-1", "expected_version": 118, "approved_by": "ops-anna",
 "changes": [{"type": "RESERVE", "pairing_id": "P-0412", "crew_id": "C-041", "other_crew_id": "R-007"}]}
```

| Result | Body |
|---|---|
| 200 applied | `{"applied": true, "roster_version": 119}` (repeat of the same option id returns the same body) |
| 409 version moved | `{"applied": false, "current_version": 120}` |
| 422 guard failed | `{"applied": false, "violations": [{"crew_id": "R-007", "code": "MIN_REST", "detail": "..."}]}` |
| 400 | invalid change (a crew does not hold the pairing, an unknown crew, no changes at all), or an `Idempotency-Key` that is not the option id; `detail` says which. crew-ops-api shows it as outcome `INVALID_PLAN` |
| 503 | PostgreSQL unreachable; `Retry-After: 5`. Answered within the pool's connection timeout (2 s) |

The option id is the idempotency key of an apply (IETF Idempotency-Key draft 09 semantics: a repeat returns
the first result). crew-ops-api sends it in the `Idempotency-Key` header as well.

Change types (same as the `changes` items in `recovery.options.v1`):

| Type | Fields | Meaning |
|---|---|---|
| `SWAP` | `crew_id`, `pairing_id`, `other_crew_id`, `other_pairing_id` | Two crews exchange pairings |
| `RESERVE` | `pairing_id`, `crew_id` (leaves), `other_crew_id` (reserve who takes it) | A reserve takes over a pairing |
| `DEADHEAD` | `crew_id`, `leg_id`, `pairing_id` | Crew rides a leg as a passenger, added to the pairing |
| `CANCEL` | `leg_id`, `pairing_id` | Leg removed from the pairing |

`GET /crews/{crewId}/duty` returns the `crew:duty` value. `GET /rosters/version` returns `{"version": n}` with an ETag.
`POST /rosters/check` takes the same body as apply and returns the guard's verdict without writing.
