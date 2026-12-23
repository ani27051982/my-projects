<!-- Author: Animesh Kumar Dubey -->

# roster-service API

`POST /rosters/apply`

```json
{"option_id": "opt-1", "scenario_id": "sc-1", "expected_version": 118, "approved_by": "ops-anna",
 "changes": [{"type": "RESERVE", "pairing_id": "P-0412", "crew_id": "C-041", "other_crew_id": "R-007"}]}
```

| Result | Body |
|---|---|
| 200 applied | `{"applied": true, "roster_version": 119}` (repeat of the same option id returns the same body) |
| 409 version moved | `{"applied": false, "current_version": 120}` |
| 422 guard failed | `{"applied": false, "violations": [{"crew_id": "R-007", "code": "MIN_REST", "detail": "..."}]}` |

Change types (same as the `changes` items in `recovery.options.v1`):

| Type | Fields | Meaning |
|---|---|---|
| `SWAP` | `crew_id`, `pairing_id`, `other_crew_id`, `other_pairing_id` | Two crews exchange pairings |
| `RESERVE` | `pairing_id`, `crew_id` (leaves), `other_crew_id` (reserve who takes it) | A reserve takes over a pairing |
| `DEADHEAD` | `crew_id`, `leg_id`, `pairing_id` | Crew rides a leg as a passenger, added to the pairing |
| `CANCEL` | `leg_id`, `pairing_id` | Leg removed from the pairing |

`GET /crews/{crewId}/duty` returns the `crew:duty` value. `GET /rosters/version` returns `{"version": n}` with an ETag.
`POST /rosters/check` takes the same body as apply and returns the guard's verdict without writing.
