"""Load tests on the running stack. Author: Animesh Kumar Dubey.

day       60 students take several exams each
overload  three times as many students, while reviewers reload their lists without a pause
rush      500 students submit within the same ten seconds

Every request goes through the gateway. With docker-compose.auth.yml running, set AUTH=1: everybody
then has an account in Keycloak and a real token. Afterwards MongoDB must hold every answer.
Needs Docker, which also runs k6. The rest is the Python standard library.

    python infra/load/run_load.py            all three
    python infra/load/run_load.py rush       one of them
"""

import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "infra/e2e"))
from check_stack import API, call, expect, wait_for  # noqa: E402
from database import stored  # noqa: E402
from people import AUTH, KEYCLOAK, identity, sign_in  # noqa: E402

TENANT = "load-test"
RUN = f"load-{int(time.time())}"
STUDENTS = {"day": 60, "overload": 180, "rush": 500}
REVIEWERS = {"overload": 200}
EXAMS_EACH = {"day": 8, "overload": 4, "rush": 1}
SAVES_EACH = {"day": 6, "overload": 6, "rush": 3}
QUESTIONS = [
    {"id": "q-1", "prompt": "Pick B", "options": ["A", "B", "C"], "correct_option": "B"},
    {"id": "q-2", "prompt": "Pick C", "options": ["A", "B", "C"], "correct_option": "C"},
]


def create_exam(part):
    choices = [{**question, "type": "multiple_choice", "points": 1} for question in QUESTIONS]
    written = {"id": "q-3", "prompt": "Explain", "type": "short_text", "options": [], "points": 5}
    exam = {
        "title": f"{part} {RUN}",
        "duration_minutes": 30,
        "max_attempts": EXAMS_EACH[part],
        "proctored": part != "rush",
        "questions": [*choices, written],
    }
    status, created = call("POST", "/v1/exams", "teacher", "instructor", exam, TENANT)
    expect(f"the exam for the {part} test is there", status, 201)
    path = f"/v1/exams/{created['exam_id']}/publish"
    call("POST", path, "teacher", "instructor", tenant=TENANT)
    return created["exam_id"]


def person(role, number):
    name = f"{role}-{number}"
    if not AUTH:
        return {"id": name, "headers": identity(name, role, TENANT)}
    return {"id": name, "refresh_token": sign_in(name, role, TENANT)["refresh_token"]}


def people(role, count):
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        return list(pool.map(lambda number: person(role, number), range(count)))


def run(part):
    print(f"\n== {part}")
    exam_id = create_exam(part)
    students, reviewers = STUDENTS[part], REVIEWERS.get(part, 0)
    notice = call("GET", "/v1/proctoring/notice", "teacher", "instructor", tenant=TENANT)[1]
    plan = {
        "part": part,
        "run": RUN,
        "api": API,
        "keycloak": KEYCLOAK,
        "exam_id": exam_id,
        "notice": notice["version"],
        "exams_each": EXAMS_EACH[part],
        "reload_seconds": 30,
        "start_seconds": 40,
        "students": people("student", students),
        "reviewers": people("reviewer", reviewers),
    }
    print(f"        {students} students and {reviewers} reviewers are signed in", flush=True)
    with tempfile.TemporaryDirectory() as folder:
        results = Path(folder)
        results.chmod(0o777)  # k6 runs as another user in its container
        (results / "plan.json").write_text(json.dumps(plan))
        k6 = subprocess.run(
            ["docker", "run", "--rm", "--network", "host", "-v", f"{results}:/results"]
            + ["-v", f"{ROOT}/infra/load:/load:ro", "grafana/k6:2.4.0"]
            + ["run", "--quiet", "--log-output=stderr", "/load/exam.js"],
            check=False,
        )
        summary = json.loads((results / "summary.json").read_text())
    exams, saves = students * EXAMS_EACH[part], students * EXAMS_EACH[part] * SAVES_EACH[part]
    expect("every save was accepted in the end", summary["answers_saved"], saves)
    wait_for("Kafka has every event", lambda: stored(exam_id)["events_not_sent"] == 0, 120)
    expect(
        "MongoDB has every exam, every answer and one event for each",
        stored(exam_id),
        {
            "attempts": exams,
            "submitted": exams,
            "saves": saves,
            "save_events": saves,
            "submit_events": exams,
            "wrong_final_answers": 0,
            "writers": students,
            "events_not_sent": 0,
        },
    )
    expect(
        "the answers came in time and none was wrong", (k6.returncode, summary["wrong"]), (0, [])
    )


def main():
    parts = sys.argv[1:] or list(STUDENTS)
    wait_for("the stack answers", lambda: call("GET", "/v1/exams", "s", "student")[0] == 200, 120)
    for part in parts:
        run(part)
    print("\nLoad tests passed.")


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
