<!-- Author: Animesh Kumar Dubey -->

# Live feed for the console (`/ws/notifications`)

A plain WebSocket served by notification-service and routed by the gateway (`/ws/**`). The console opens
`wss://<gateway>/ws/notifications?access_token=<jwt>`; browsers cannot set headers on a WebSocket, so this is
the one path where the token may come in the query (an `Authorization: Bearer` header works too). The token
must be a valid realm JWT with one of the roles `controller`, `scheduler`, `viewer`, `rules-owner` or
`ml-owner`; otherwise the upgrade is refused with 401 or 403.

Every message is one JSON text frame:

```json
{"type": "roster.changed", "data": {"event_id": "...", "option_id": "opt-1", "roster_version": 120, "crew_ids": ["C-041"], "changes": []}}
```

| `type` | `data` | From topic |
|---|---|---|
| `roster.changed` | the `roster.changed.v1` event | roster-service, after an approved plan is applied |
| `risk.items` | the `risk.items.v1` event | risk-engine |
| `recovery.options` | the `recovery.options.v1` event | recovery solver |
| `briefing.ready` | the `briefing.ready.v1` event | briefing-service |
| `heartbeat` | `{"at": "2026-12-23T10:00:00Z"}` | every `LIVE_HEARTBEAT` (15 s) |

- `data` is the event exactly as published, so its schema is the topic's file in [`events/`](events).
- Each replica reads the topics from the latest offset with its own consumer group; there is no replay. After
  a reconnect the console reloads the board over HTTP.
- When the token expires the server closes the socket with code `4401` ("access token expired"); the console
  reconnects with a fresh token. A socket that cannot keep up (5 s per message, 512 KiB buffered) is closed
  with 1011 and reconnects.
- Messages sent by the console are ignored.
- When the socket fails to open twice, the console falls back to crew-ops-api's server-sent events at
  `GET /api/v1/stream`.
