"""Failure tests on the running stack: break one thing, watch what students and operators get.

Author: Animesh Kumar Dubey. Start the stack with docker-compose.yml and docker-compose.faults.yml,
or let `make faults` do both. This script needs the same COMPOSE_FILE and COMPOSE_PROJECT_NAME.
After every failure the same must be true: students could go on, no answer was lost, and the right
alert reached the mailbox. Uses only the Python standard library and Docker.

    python infra/faults/run_faults.py            everything, about 15 minutes
    python infra/faults/run_faults.py kafka      one of: policy, kafka, worker, database
"""

import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "infra/e2e"))
from check_stack import QUIET, call, expect, get, iso, wait_for  # noqa: E402
from database import THREE_MEMBERS, mongo, stored  # noqa: E402

TOXIPROXY = "http://localhost:8474"
TENANT = "fault-test"
RUN = f"fault-{int(time.time())}"
STUDENTS = 10


def compose(*command):
    subprocess.run(["docker", "compose", *command], cwd=ROOT, check=True, capture_output=True)


def connection(name, enabled):
    request = urllib.request.Request(
        f"{TOXIPROXY}/proxies/{name}",
        data=json.dumps({"enabled": enabled}).encode(),
        headers={"User-Agent": "exam-fault-tests"},  # it refuses callers that look like a browser
    )
    urllib.request.urlopen(request, timeout=10).close()


class Class:
    """Students who keep saving. A save that is refused goes out again, as the browser does."""

    def __init__(self, name):
        self.questions = [
            {"id": "q-2", "prompt": "Pick C", "type": "multiple_choice", "points": 1}
            | {"options": ["A", "C"], "correct_option": "C"},
            {"id": "q-3", "prompt": "Explain", "type": "short_text", "points": 5},
        ]
        exam = {
            "title": f"{name} {RUN}",
            "duration_minutes": 60,
            "proctored": True,
            "questions": self.questions,
        }
        self.exam = self.teacher("POST", "/v1/exams", exam)["exam_id"]
        self.teacher("POST", f"/v1/exams/{self.exam}/publish")
        self.students = [f"{name}-{number}" for number in range(STUDENTS)]
        notice = self.teacher("GET", "/v1/proctoring/notice")["version"]
        choices = {"notice_version": notice, "camera": True, "microphone": True, "keystrokes": True}
        self.attempts = {}
        for student in self.students:
            path = f"/v1/exams/{self.exam}/attempts"
            key = {"Idempotency-Key": f"{RUN}-{student}"}
            status, attempt = call("POST", path, student, "student", None, TENANT, key)
            assert status == 201, attempt
            self.attempts[student] = f"/v1/attempts/{attempt['attempt_id']}"
            path = f"{self.attempts[student]}/proctor/consent"
            assert call("PUT", path, student, "student", choices, TENANT)[0] == 200
        self.saved = dict.fromkeys(self.students, 0)
        self.waits, self.longest, self.problems = 0, 0.0, []
        self.going = True
        self.threads = [threading.Thread(target=self._write, args=(s,)) for s in self.students]

    def teacher(self, method, path, body=None):
        status, answer = call(method, path, "teacher", "instructor", body, TENANT)
        assert status < 300, answer
        return answer

    def __enter__(self):
        for thread in self.threads:
            thread.start()
        return self

    def __exit__(self, *exc):
        self.going = False
        for thread in self.threads:
            thread.join()

    def _write(self, student):
        while self.going:
            self._save(student, "q-3", f"Written by {student}, line {self.saved[student] + 1}")
            time.sleep(1)
        self._save(student, "q-2", "C")
        status = self._until_answered("POST", f"{self.attempts[student]}/submit", student, None)
        if status != 200:
            self.problems.append(f"submit of {student}: {status}")

    def _save(self, student, question, answer):
        body = {"question_id": question, "answer": answer, "sequence": self.saved[student] + 1}
        path = f"{self.attempts[student]}/answers"
        status = self._until_answered("PUT", path, student, body)
        if status == 200:
            self.saved[student] += 1
        else:
            self.problems.append(f"save of {student}: {status}")

    def _until_answered(self, method, path, student, body):
        """Send until the answer is not "try again". No connection at all counts as "try again"."""
        began = time.monotonic()
        while True:
            try:
                status = call(method, path, student, "student", body, TENANT)[0]
            except OSError:
                status = 0
            if 0 < status < 500 and status != 429:
                self.longest = max(self.longest, time.monotonic() - began)
                return status
            self.waits += 1
            time.sleep(1)

    def check(self, seconds=180, **where):
        print(
            f"        {sum(self.saved.values())} saves, {self.waits} sent again, "
            f"the longest wait was {self.longest:.1f} s"
        )
        expect("every student could save and submit", self.problems, [])
        saves = sum(self.saved.values())
        wanted = {
            "attempts": STUDENTS,
            "submitted": STUDENTS,
            "saves": saves,
            "save_events": saves,
            "submit_events": STUDENTS,
            "wrong_final_answers": 0,
            "writers": STUDENTS,
            "events_not_sent": 0,
        }
        wait_for(
            "Kafka got every event",
            lambda: stored(self.exam, **where)["events_not_sent"] == 0,
            seconds,
        )
        expect("no answer and no event was lost", stored(self.exam, **where), wanted)

    def measure(self, student, sequence):
        """One window of measurements, which becomes a risk signal."""
        window = {**QUIET, "camera_seconds": 5, "microphone_seconds": 5, "typing_seconds": 0}
        body = {
            "sequence": sequence,
            "started_at": iso(time.time() - 5),
            "duration_seconds": 5,
            **window,
        }
        path = f"{self.attempts[student]}/proctor/windows"
        return call("POST", path, student, "student", body, TENANT)[0]


def expect_alert(name, since, seconds=300):
    """The alert started after ``since`` and the operators' newest mail about it says so."""

    def mailed():
        active = [
            alert
            for alert in get("http://localhost:9093/api/v2/alerts?active=true")
            if alert["labels"]["alertname"] == name
            and datetime.fromisoformat(alert["startsAt"]).timestamp() >= since
        ]
        box = get("http://localhost:8025/api/v1/messages?limit=500")["messages"]  # newest first
        news = [mail["Subject"] for mail in box if name in mail["Subject"]]
        return bool(active and news) and "FIRING" in news[0]

    wait_for(f"alert {name} was mailed", mailed, seconds)


def scores(exam_id):
    """How many attempts have a score that came back through Kafka to the exam service."""
    attempts = f"db.attempts.distinct('_id', {{ exam_id: '{exam_id}' }})"
    return mongo(f"print(db.risk_assessments.countDocuments({{ _id: {{ $in: {attempts} }} }}))")


def search():
    began = time.monotonic()
    status, answer = call(
        "GET", "/v1/policies/search?q=second+person", "reviewer-9", "reviewer", tenant="demo-tenant"
    )
    return status, answer, time.monotonic() - began


def policy_search_down():
    print("\n== The policy search is cut off")
    expect("it works before", search()[0], 200)
    since = time.time()
    connection("policy-search", False)
    try:
        for _ in range(12):
            last = search()
            time.sleep(0.3)
        expect("a reviewer hears that it is not available", last[0], 503)
        expect("and hears it at once", last[2] < 0.5, True)
        lists = call("GET", "/v1/reviews?status=open", "reviewer-9", "reviewer")
        expect("the review list still works", lists[0], 200)
        expect_alert("PolicySearchBreakerOpen", since)
    finally:
        connection("policy-search", True)
    wait_for("it works again by itself", lambda: search()[0] == 200, 90)


def kafka_down():
    print("\n== Kafka is cut off")
    since = time.time()
    with Class("kafka") as group:
        connection("kafka", False)
        try:
            for student in group.students:
                expect(f"measurements of {student} are taken", group.measure(student, 1), 202)
            expect_alert("OutboxNotDraining", since, 420)
            waiting = stored(group.exam)["events_not_sent"]
            expect("events wait in the outbox", waiting > 100, True)
        finally:
            connection("kafka", True)
    group.check()
    wait_for("every measurement got its score", lambda: scores(group.exam) == STUDENTS, 120)


def risk_worker_down():
    print("\n== The AI service is stopped")
    since = time.time()
    with Class("worker") as group:
        compose("stop", "ai-risk")
        try:
            for student in group.students:
                expect(f"measurements of {student} are taken", group.measure(student, 1), 202)
            expect_alert("ServiceDown", since)
        finally:
            compose("start", "ai-risk")
    group.check()
    wait_for("the scores came afterwards", lambda: scores(group.exam) == STUDENTS, 180)


def database_down():
    print("\n== The main MongoDB server is stopped")
    hello = "print(JSON.stringify(db.hello().primary))"
    primary = mongo(hello).split(":")[0]
    other = "mongodb-2" if primary != "mongodb-2" else "mongodb-3"
    print(f"        it is {primary}")
    since = time.time()
    with Class("database") as group:
        time.sleep(20)
        compose("kill", primary)
        try:
            before = sum(group.saved.values())
            wait_for(
                "saves go on with a new main server",
                lambda: sum(group.saved.values()) > before + 2 * STUDENTS,
                90,
            )
            expect_alert("DatabaseServerDown", since)
        finally:
            compose("start", primary)
    group.check(service=other, address=THREE_MEMBERS)


TESTS = {
    "policy": policy_search_down,
    "kafka": kafka_down,
    "worker": risk_worker_down,
    "database": database_down,
}


def main():
    wait_for("the stack answers", lambda: call("GET", "/v1/exams", "s", "student")[0] == 200, 120)
    for name in sys.argv[1:] or TESTS:
        TESTS[name]()
    print("\nAll failure tests passed.")


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
