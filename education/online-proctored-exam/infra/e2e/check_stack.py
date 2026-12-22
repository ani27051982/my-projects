"""End-to-end check of the running local stack. Author: Animesh Kumar Dubey.

Uses only the Python standard library. Start the stack with `docker compose up --build -d`, then run
`python infra/e2e/check_stack.py`. It takes a little over a minute, because the server refuses
measurements that cover more time than has really passed.
"""

import concurrent.futures
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

API = os.getenv("API_URL", "http://localhost:5173/api")  # through the web proxy, like a browser
TENANT = "demo-tenant"
RUN = uuid.uuid4().hex[:8]
QUIET = {
    "focus_loss_count": 0,
    "focus_away_seconds": 0,
    "fullscreen_exit_count": 0,
    "paste_count": 0,
    "network_drop_count": 0,
    "camera_seconds": 60,
    "face_missing_seconds": 0,
    "multiple_faces_seconds": 0,
    "gaze_away_seconds": 1,
    "low_light_seconds": 0,
    "microphone_seconds": 60,
    "voice_seconds": 0,
    "typing_seconds": 20,
    "typing_rhythm_shift": 0.2,
}
WORTH_A_LOOK = {**QUIET, "multiple_faces_seconds": 40, "voice_seconds": 45, "gaze_away_seconds": 30}


def call(method, path, user, role, body=None, tenant=TENANT, headers=None):
    request = urllib.request.Request(
        API + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "X-Tenant-ID": tenant,
            "X-User-ID": user,
            "X-User-Role": role,
            **(headers or {}),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            text = response.read()
            return response.status, json.loads(text) if text else None
    except urllib.error.HTTPError as error:
        text = error.read()
        try:
            return error.code, json.loads(text)
        except ValueError:
            return error.code, text.decode(errors="replace")


def expect(what, actual, wanted):
    if actual != wanted:
        sys.exit(f"FAILED {what}: expected {wanted!r}, got {actual!r}")
    print(f"ok      {what}")


def wait_for(what, check, seconds=60):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = check()
        if found:
            print(f"ok      {what}")
            return found
        time.sleep(1)
    sys.exit(f"FAILED {what}: nothing after {seconds} s")


def create_exam():
    exam = {
        "title": f"End-to-end check {RUN}",
        "description": "",
        "duration_minutes": 30,
        "max_attempts": 1,
        "proctored": True,
        "questions": [
            {
                "id": "mc",
                "prompt": "Pick B",
                "type": "multiple_choice",
                "options": ["A", "B"],
                "points": 2,
                "correct_option": "B",
            },
            {"id": "text", "prompt": "Explain", "type": "short_text", "options": [], "points": 5},
        ],
    }
    status, created = call("POST", "/v1/exams", "instructor-1", "instructor", exam)
    expect("an instructor creates a draft", (status, created["status"]), (201, "draft"))
    exam_id = created["exam_id"]
    expect(
        "a student can't see a draft", call("GET", f"/v1/exams/{exam_id}", "s", "student")[0], 404
    )
    expect(
        "a student can't create an exam", call("POST", "/v1/exams", "s", "student", exam)[0], 403
    )
    expect(
        "the exam is published",
        call("POST", f"/v1/exams/{exam_id}/publish", "instructor-1", "instructor")[0],
        200,
    )
    seen = call("GET", f"/v1/exams/{exam_id}", "s", "student")[1]
    expect("a student never gets the solutions", "correct_option" in json.dumps(seen), False)
    return exam_id


def start(exam_id, student):
    status, attempt = call(
        "POST",
        f"/v1/exams/{exam_id}/attempts",
        student,
        "student",
        headers={"Idempotency-Key": f"key-{RUN}-{student}"},
    )
    expect(f"{student} starts", status, 201)
    return attempt["attempt_id"]


def consent(attempt_id, student):
    version = call("GET", "/v1/proctoring/notice", student, "student")[1]["version"]
    choices = {"notice_version": version, "camera": True, "microphone": True, "keystrokes": True}
    status, session = call(
        "PUT", f"/v1/attempts/{attempt_id}/proctor/consent", student, "student", choices
    )
    expect(f"{student} agrees to all signals", (status, len(session["active_signals"])), (200, 4))


def send_window(attempt_id, student, sequence, measured):
    body = {
        "sequence": sequence,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "duration_seconds": 60,
        **measured,
    }
    return call("POST", f"/v1/attempts/{attempt_id}/proctor/windows", student, "student", body)[0]


def check_answers(exam_id, attempt_id, student):
    path = f"/v1/attempts/{attempt_id}/answers"

    def save(question, answer, sequence):
        return call(
            "PUT",
            path,
            student,
            "student",
            {"question_id": question, "answer": answer, "sequence": sequence},
        )[0]

    expect("an answer is saved", save("mc", "B", 1), 200)
    expect("the same save again is fine", save("mc", "B", 1), 200)
    expect("a late, older save is refused", save("mc", "A", 1), 409)
    expect("an unknown question is refused", save("nope", "B", 2), 400)
    with concurrent.futures.ThreadPoolExecutor(20) as pool:
        codes = list(pool.map(lambda n: save("text", f"version {n}", 100 + n), range(20)))
    expect("20 saves at once give only 200 or 409", set(codes) <= {200, 409}, True)
    expect(
        "saving the final text works",
        save("text", "Because both happen or neither does.", 500),
        200,
    )
    resumed = call("GET", f"/v1/exams/{exam_id}/attempts/current", student, "student")[1]
    expect(
        "a refresh finds the same attempt and answers",
        (resumed["attempt_id"], resumed["answers"]["mc"]),
        (attempt_id, "B"),
    )
    expect(
        "another student can't read it",
        call("GET", f"/v1/attempts/{attempt_id}", "someone-else", "student")[0],
        403,
    )
    expect(
        "another tenant can't find it",
        call("GET", f"/v1/attempts/{attempt_id}", student, "student", tenant="other")[0],
        404,
    )


def find_case(attempt_id):
    cases = call("GET", "/v1/reviews?status=open", "reviewer-1", "reviewer")[1]
    return next((case for case in cases if case["attempt_id"] == attempt_id), None)


def check_review(attempt_id, student):
    case_id = find_case(attempt_id)["case_id"]
    detail = call("GET", f"/v1/reviews/{case_id}", "reviewer-1", "reviewer")[1]
    expect(
        "the reviewer sees score, reasons and timeline",
        (detail["risk"]["model_kind"], bool(detail["risk"]["reasons"]), len(detail["timeline"])),
        ("additive", True, 2),
    )
    print(
        "        reasons:",
        [
            (reason["label"], round(reason["contribution"], 2))
            for reason in detail["risk"]["reasons"]
        ],
    )
    status, found = call(
        "GET", "/v1/policies/search?q=second+person+in+view", "reviewer-1", "reviewer"
    )
    expect(
        "policy search answers with a citation",
        (status, bool(found["passages"][0]["document_id"])),
        (200, True),
    )
    decision = {"outcome": "needs_follow_up", "reason": "Two people in view for most of the exam."}
    path = f"/v1/reviews/{case_id}/decision"
    expect(
        "the reviewer decides with a reason",
        call("PUT", path, "reviewer-1", "reviewer", decision)[0],
        200,
    )
    expect(
        "a second decision is refused",
        call("PUT", path, "reviewer-2", "reviewer", decision)[0],
        409,
    )
    seen = call("GET", f"/v1/attempts/{attempt_id}/review", student, "student")[1]
    expect(
        "the student reads the reason, not the name",
        (seen["reason"], "reviewer_id" in seen),
        (decision["reason"], False),
    )
    appeal = {"statement": "My sister walked through the room to get her charger."}
    expect(
        "the student appeals",
        call("POST", f"/v1/attempts/{attempt_id}/appeal", student, "student", appeal)[0],
        201,
    )
    path, answer = (
        f"/v1/reviews/{case_id}/appeal-decision",
        {"outcome": "overturned", "reason": "Explained."},
    )
    expect(
        "the first reviewer can't settle the appeal",
        call("PUT", path, "reviewer-1", "reviewer", answer)[0],
        403,
    )
    expect(
        "a second reviewer can",
        call("PUT", path, "reviewer-2", "reviewer", answer)[1]["status"],
        "closed",
    )


def check_marking(attempt_id, student):
    result = f"/v1/attempts/{attempt_id}/result"
    waiting = call("GET", result, student, "student")[1]
    expect(
        "written answers wait for a person",
        (waiting["status"], waiting["score"]),
        ("awaiting_marking", None),
    )
    mark = {"question_id": "text", "points": 4, "comment": "Good."}
    expect(
        "the instructor marks",
        call("PUT", f"/v1/attempts/{attempt_id}/marks", "instructor-1", "instructor", mark)[0],
        200,
    )
    final = call("GET", result, student, "student")[1]
    expect(
        "the result is final and the review didn't change it",
        (final["status"], final["score"]),
        ("final", 6),
    )


def main():
    wait_for("the stack answers", lambda: call("GET", "/v1/exams", "s", "student")[0] == 200, 120)
    exam_id = create_exam()
    honest, flagged = f"honest-{RUN}", f"flagged-{RUN}"
    attempts = {student: start(exam_id, student) for student in (honest, flagged)}
    began = time.monotonic()
    for student, attempt_id in attempts.items():
        consent(attempt_id, student)
        expect(
            "the first window is taken",
            send_window(attempt_id, student, 1, QUIET if student == honest else WORTH_A_LOOK),
            202,
        )
    expect("a repeated window is ignored", send_window(attempts[honest], honest, 1, QUIET), 202)
    expect(
        "more time than has passed is refused", send_window(attempts[honest], honest, 2, QUIET), 400
    )
    check_answers(exam_id, attempts[flagged], flagged)
    time.sleep(max(0, 62 - (time.monotonic() - began)))
    for student, attempt_id in attempts.items():
        expect(
            "the second window is taken",
            send_window(attempt_id, student, 2, QUIET if student == honest else WORTH_A_LOOK),
            202,
        )
    wait_for(
        "Kafka, the AI model and Kafka again open a review case",
        lambda: find_case(attempts[flagged]),
    )
    for student, attempt_id in attempts.items():
        expect(
            f"{student} submits",
            call("POST", f"/v1/attempts/{attempt_id}/submit", student, "student")[1]["status"],
            "submitted",
        )
    second = call(
        "POST",
        f"/v1/exams/{exam_id}/attempts",
        flagged,
        "student",
        headers={"Idempotency-Key": f"again-{RUN}"},
    )[0]
    expect("a second attempt is refused when one is allowed", second, 409)
    check_review(attempts[flagged], flagged)
    check_marking(attempts[flagged], flagged)
    expect(
        "the honest student has no review case",
        call("GET", f"/v1/attempts/{attempts[honest]}/review", honest, "student")[0],
        404,
    )
    expect(
        "internal endpoints are not reachable",
        call("GET", "/actuator/prometheus", "s", "student")[0],
        404,
    )
    print("\nEverything works end to end.")


if __name__ == "__main__":
    main()
