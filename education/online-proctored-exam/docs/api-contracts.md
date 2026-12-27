<!-- Author: Animesh Kumar Dubey -->
# API and event contracts

The API gateway is the only way in. In the local stack it serves the web app at `http://localhost:5173` and the exam API at `http://localhost:5173/api/v1/...`. The exam service and the AI risk service have no port of their own there. The paths below leave out the prefix `/api`. Every answer carries an `X-Trace-Id`, which finds the request in Jaeger and in the logs. All JSON uses `snake_case`. Times are ISO 8601 in UTC.

## Who is calling

Every call needs a tenant, a user and a role (`student`, `instructor`, `reviewer` or `admin`).

- **`prod` profile:** they come only from a signed token: claims `tenant_id`, `sub` and `role`, audience `exam-api`. Both the gateway and the exam service check it. Identity headers sent by the client are dropped.
- **`local` profile:** they come from the headers `X-Tenant-ID`, `X-User-ID` and `X-User-Role`. This is a stand-in for a sign-in on your own computer and must never be exposed.

## Errors

`{"error": {"code": "CONFLICT", "message": "exam time is over"}, "timestamp": "..."}`

`timestamp` is missing where the gateway or the priority guard refuses a request before the exam service has looked at it.

| Status | Code | When |
|---|---|---|
| 400 | `INVALID_REQUEST` | A field, header or answer is missing or not allowed |
| 401 | `UNAUTHORIZED` | No valid token (`prod`) |
| 403 | `FORBIDDEN` | The role may not do this, or the attempt belongs to someone else |
| 404 | `NOT_FOUND` | Nothing with this ID in this tenant |
| 409 | `CONFLICT` | Stale sequence, time over, already submitted, no attempts left, not open yet or closed, already decided, not decidable yet because the exam is still running, a question bank that somebody else changed |
| 413 | none | The request is larger than 256 KB |
| 429 | `TOO_MANY_REQUESTS` | One person sends too much. `Retry-After` says when to come back. |
| 503 | `BUSY` | The exam service has too much to do and refuses this kind of request for now. `Retry-After: 2` |
| 503 | `UNAVAILABLE` | A service behind the gateway doesn't answer, or the policy search is not available |

A client waits and sends the same request again after 429 and 503. That is safe: a save has a sequence, a start has an idempotency key, a window has a number.

| Lane | Requests | For each person | Let in while fewer are in progress |
|---|---|---|---|
| Answers | Start, load the exam, save, submit, consent | 5 a second, 20 at once | 64 |
| Measurements | Proctoring windows | 1 a second, 10 at once | 48 |
| Everything else | Lists, editors, marking, reviews, policy search | 5 a second, 30 at once | 32 |

## Exams

| Method and path | Role | Body or notes |
|---|---|---|
| `POST /v1/exams` | instructor, admin | `{"title", "description", "duration_minutes": 1..600, "max_attempts": 1..10 (default 1), "proctored": true, "opens_at": null, "closes_at": null, "shuffle_questions": false, "shuffle_options": false, "draws": [{"bank_id", "count": 1..200}], "questions": [{"id", "prompt", "type": "multiple_choice" or "short_text", "options": [], "points": 1.., "correct_option": "B"}]}`. Returns 201 and a draft. `correct_option` is required for multiple choice. An exam needs a question or a draw. `opens_at` and `closes_at` limit when a student may start; who starts in time gets the whole time. |
| `POST /v1/exams/{exam_id}/publish` | instructor, admin | Safe to repeat. Copies the questions of the banks it draws from into the exam, so a later change to a bank doesn't reach it. 404 when a bank is gone, 400 when it is too small or its questions are worth different points. |
| `GET /v1/exams` | any | Staff see every exam in the tenant, students see published ones. Items: `exam_id, title, description, duration_minutes, max_attempts, proctored, question_count, opens_at, closes_at, status, version, server_time`. `question_count` is the length of one student's paper. |
| `GET /v1/exams/{exam_id}` | any | Staff get the exam with all `questions`, `correct_option` and, for copies, `bank_id`. Students get it without questions: theirs come with the attempt. |
| `GET /v1/exams/{exam_id}/attempts?after=...` | instructor, admin | Up to 500 attempts, newest first. `after` is optional: the `attempt_id` that ended the page before. Each one has the answers and `"marks": [{"question_id", "points", "marked_by", "comment"}]` |
| `PUT /v1/exams/{exam_id}/accommodations/{student_id}` | instructor, admin | `{"extra_time_percent": 0..200, "disabled_signals": ["camera", "microphone", "keystrokes"]}`. The reason is never asked for or stored. Both also count for an attempt that is open now: its `expires_at` moves back, never forward, and a signal is switched off at once. A signal that is allowed again counts from the student's next consent. |
| `GET /v1/exams/{exam_id}/accommodations` | instructor, admin | List |

## Question banks

| Method and path | Role | Body or notes |
|---|---|---|
| `POST /v1/question-banks` | instructor, admin | `{"name", "description", "questions": [1 to 500, as in an exam]}`. 201, version 1. The whole request may have 256 KB, so 500 questions fit only at about 500 bytes each |
| `GET /v1/question-banks` | instructor, admin | `bank_id, name, description, question_count, points, version, updated_at`. `points` is null when the questions are worth different points. An exam can't draw from such a bank, because the papers would not be worth the same. |
| `GET /v1/question-banks/{bank_id}` | instructor, admin | With its `questions` |
| `PUT /v1/question-banks/{bank_id}` | instructor, admin | The same body and the `version` that was loaded. 409 when somebody else saved in between |
| `DELETE /v1/question-banks/{bank_id}` | instructor, admin | 204. Published exams keep their copies |

## Attempts

| Method and path | Role | Body or notes |
|---|---|---|
| `POST /v1/exams/{exam_id}/attempts` | student | Header `Idempotency-Key` (8 to 128 characters). 201. If an attempt is already open, that one is returned and its timer keeps running. |
| `GET /v1/exams/{exam_id}/attempts/current` | student | The open attempt, or 404 |
| `GET /v1/attempts` | student | The student's own attempts in all exams, newest first |
| `GET /v1/attempts/{attempt_id}` | student | |
| `PUT /v1/attempts/{attempt_id}/answers` | student | `{"question_id", "answer": "text", "sequence": n}`. `sequence` must be higher than the last accepted one. Sending the same save again returns 200. |
| `POST /v1/attempts/{attempt_id}/submit` | student | Safe to repeat |
| `GET /v1/attempts/{attempt_id}/result` | student | `{"attempt_id", "status": "in_progress" or "awaiting_marking" or "final", "score", "max_score", "questions": [{"question_id", "points", "max_points", "marked_by": "auto" or "instructor" or null, "comment"}]}`. `score` is null until `final`. The points for multiple choice are there right after submitting, also when the student has attempts left. |
| `PUT /v1/attempts/{attempt_id}/marks` | instructor, admin | `{"question_id", "points", "comment"}` for a short text question of a submitted attempt |

Attempt: `{"attempt_id", "exam_id", "exam_version", "attempt_number", "student_id", "status": "in_progress" or "submitted", "submit_reason": "student" or "time_expired" or null, "sequence", "answers": {"q-1": "text"}, "question_ids": ["q-2", "q-1"], "questions": [...], "created_at", "expires_at", "submitted_at", "server_time"}`. `questions` is the student's own paper in its own order, without solutions; a save and a submission leave it out. `expires_at` can become later while the attempt is open, so a client asks for the attempt once more before it submits at zero. The browser shows the time left from `expires_at` minus `server_time`, so a wrong clock on the student's computer doesn't matter. The server closes attempts whose time is over.

## Proctoring

| Method and path | Role | Body or notes |
|---|---|---|
| `GET /v1/proctoring/notice` | any | `{"version", "retention_days", "sections": [{"title", "text"}]}` |
| `PUT /v1/attempts/{attempt_id}/proctor/consent` | student | `{"notice_version", "camera": bool, "microphone": bool, "keystrokes": bool}`. Each signal is a separate choice. Saying no never blocks the exam. |
| `DELETE /v1/attempts/{attempt_id}/proctor/consent` | student | Withdraws consent for the rest of the attempt |
| `GET /v1/attempts/{attempt_id}/proctor` | student | Session, or 404 before a choice is made |
| `POST /v1/attempts/{attempt_id}/proctor/windows` | student | One window of measurements. 202 with `{"active_signals": [...]}`, what may still be measured. The same `sequence` again is ignored. |

Session: `{"attempt_id", "notice_version", "camera", "microphone", "keystrokes", "withdrawn": bool, "active_signals": ["browser", "camera", ...], "windows_received", "consented_at"}`. `active_signals` leaves out what the student declined and what an accommodation switches off; `browser` is always there for a proctored exam.

Window: numbers only. No picture, sound, key or text ever leaves the student's device.

```json
{"sequence": 1, "started_at": "...", "duration_seconds": 15,
 "focus_loss_count": 0, "focus_away_seconds": 0, "fullscreen_exit_count": 0, "paste_count": 0, "network_drop_count": 0,
 "camera_seconds": 15, "face_missing_seconds": 0, "multiple_faces_seconds": 0, "gaze_away_seconds": 1.5, "low_light_seconds": 0,
 "microphone_seconds": 15, "voice_seconds": 0,
 "typing_seconds": 6, "typing_rhythm_shift": 0.4}
```

Every value is 0 or more and at most: seconds fields `duration_seconds` (1 to 60), counts 100, `typing_rhythm_shift` 10. The server sets the values of inactive signals to 0.

## Reviews and appeals

| Method and path | Role | Body or notes |
|---|---|---|
| `GET /v1/reviews?status=open` | reviewer, admin | Up to 100 cases, highest score first. `status` is optional: `open`, `decided`, `appealed`, `closed`. |
| `POST /v1/reviews` | reviewer, admin | `{"attempt_id"}` opens a case by hand |
| `GET /v1/reviews/{case_id}` | reviewer, admin | Case, risk, session and timeline |
| `PUT /v1/reviews/{case_id}/decision` | reviewer, admin | `{"outcome": "no_action" or "needs_follow_up" or "confirmed_violation", "reason"}`. Once only, and 409 while the attempt is in progress. |
| `PUT /v1/reviews/{case_id}/appeal-decision` | reviewer, admin | `{"outcome": "upheld" or "overturned", "reason"}`. Must be a different person from the first reviewer. |
| `GET /v1/attempts/{attempt_id}/review` | student | `{"status", "outcome", "reason", "decided_at", "appeal"}`, or 404 when there is no case or the attempt isn't submitted yet. The student never sees who the reviewers are. |
| `POST /v1/attempts/{attempt_id}/appeal` | student | `{"statement": 20 to 4000 characters}` after a decision other than `no_action` |
| `GET /v1/policies/search?q=...` | reviewer, admin | `{"passages": [{"document_id", "title", "section", "excerpt", "score"}]}` |

Case: `{"case_id", "attempt_id", "source": "risk_model" or "manual", "status", "score", "reviewer_id", "outcome", "reason", "created_at", "decided_at", "appeal": {"statement", "created_at", "reviewer_id", "outcome", "reason", "decided_at"} or null}`.

Case detail adds `"attempt_status"` (`in_progress` or `submitted`), `"risk"` (the signal below, or null), `"session"` (or null) and `"timeline"` (windows in order, same fields as sent).

## AI risk service (internal)

| Method and path | Notes |
|---|---|
| `GET /health/live`, `GET /health/ready` | Ready is 503 while the Kafka worker is enabled but not running |
| `GET /metrics` | Prometheus |
| `GET /v1/model` | Version, kind, threshold, features and evaluation summary |
| `POST /v1/signals` | `{"attempt_id", "active_signals": [...], "session": {...}}` returns a signal |
| `GET /v1/policies/search?tenant_id=...&q=...&limit=5` | Passages from the tenant's policies and the shared ones |

Signal: `{"signal_id", "attempt_id", "model_version", "model_kind": "additive" or "rules", "score": 0..1, "threshold", "requires_human_review": bool, "reasons": [{"feature", "label", "value", "contribution"}], "data_quality": [{"code", "message"}], "observed_seconds"}`. `reasons` holds what raised the score, largest first, and the contributions are exact, not estimated. `label` says what was measured. `value` is what the model used, taken over at least five minutes, so for a shorter session it is lower. A signal is a request for a person to look, never a verdict.

## Events (Kafka)

Every message has a `traceparent` header, so one trace goes from the browser's request through Kafka to the model and back. Envelope: `{"event_id", "tenant_id", "aggregate_id", "event_type", "schema_version": 1, "occurred_at", "payload"}`. The key is `aggregate_id`. Delivery is at least once, so consumers drop repeats by `event_id`.

| Topic | From | Payload |
|---|---|---|
| `exam.draft.created.v1`, `exam.published.v1` | exam API | `exam_id, version` |
| `exam.attempt.started.v1` | exam API | `attempt_id, exam_id, exam_version, attempt_number, expires_at` at the start. Extra time given later sends no event |
| `exam.answer.saved.v1` | exam API | `attempt_id, question_id, sequence`, never the answer |
| `exam.attempt.submitted.v1` | exam API | `attempt_id, exam_id, exam_version, answer_count, submit_reason` |
| `proctor.features.v1` | exam API | `attempt_id, exam_id, window_sequence, active_signals, session` |
| `proctor.signal.generated.v1` | AI service | The signal above |
| `proctor.features.dlq.v1` | AI service | Messages that can't be read, with `error_type` and the original text |
| `proctor.signal.generated.v1.dlq` | exam API | Signals that can't be read, unchanged |
| `review.case.opened.v1` | exam API | `case_id, attempt_id, source` |
| `review.appeal.opened.v1` | exam API | `case_id, attempt_id` |
| `review.decision.recorded.v1`, `review.appeal.decided.v1` | exam API | `case_id, attempt_id, reviewer_id, outcome`, never the written reason or statement |

`session` holds the totals of all windows so far: `windows, observed_seconds`, the sum of every seconds and count field of a window under the same name, and the highest `typing_rhythm_shift`.
