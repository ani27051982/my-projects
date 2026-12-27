<!-- Author: Animesh Kumar Dubey -->

# Online Proctored Examination Platform

[![CI](https://github.com/ani27051982/my-projects/actions/workflows/online-proctored-exam.yml/badge.svg?branch=main)](https://github.com/ani27051982/my-projects/actions/workflows/online-proctored-exam.yml)
[![Python coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ani27051982/my-projects/badges/online-proctored-exam-python.json)](https://github.com/ani27051982/my-projects/actions/workflows/online-proctored-exam.yml)
[![Java coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ani27051982/my-projects/badges/online-proctored-exam-java.json)](https://github.com/ani27051982/my-projects/actions/workflows/online-proctored-exam.yml)
[![Gateway coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ani27051982/my-projects/badges/online-proctored-exam-gateway.json)](https://github.com/ani27051982/my-projects/actions/workflows/online-proctored-exam.yml)
[![Frontend coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ani27051982/my-projects/badges/online-proctored-exam-frontend.json)](https://github.com/ani27051982/my-projects/actions/workflows/online-proctored-exam.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](../../LICENSE)

Online exams that don't lose answers, and proctoring that a student can say no to. Face, gaze, voice and typing are measured **on the student's own device, and only numbers leave it**: no video, no sound, no keys. A model with exact reasons puts unusual sessions in front of a reviewer. A person decides, the student reads why, and a second person settles an appeal.

All data is synthetic. The risk model has never seen a real exam or a real student, see its [model card](models/MODEL_CARD.md).

| The exam | A review case |
|---|---|
| ![Exam room with the answers saved, the time left and what is measured now](docs/images/student-room.png) | ![Review case with the score, its reasons and what to keep in mind](docs/images/reviewer-case.png) |

More screens: [consent](docs/images/student-consent.png), [question editor](docs/images/instructor-editor.png), [timeline of a session](docs/images/reviewer-timeline.png), [the student's view of a decision](docs/images/student-review.png), [Grafana](docs/images/grafana.png).

## What it does

1. An **instructor** writes and publishes an exam, or keeps question banks and lets every student get a different paper worth the same points. They set when it can be started, give extra time or switch signals off for a student, and mark written answers. Multiple choice is marked by the server.
2. A **student** answers with autosave. The server owns the clock, a refresh or a lost connection continues where it was, and the server submits what was saved when the time is over.
3. **Proctoring** asks for camera, microphone and typing rhythm one by one. Saying no to all of them still gives a full exam. MediaPipe finds face landmarks in the browser, and every 15 seconds one set of numbers is sent.
4. The **gateway** (Spring Cloud Gateway) is the only way in. It checks the token and gives each person, not each address, an allowance. When too much arrives, the exam service refuses lists first, then measurements, and answers last. Browsers wait and send again.
5. The **exam service** (Java 21, Spring Boot 4.2) stores every change with its event in one MongoDB transaction. A leased relay sends the events to Kafka.
6. The **risk worker** (Python, FastAPI) scores the running totals with a **neural additive model**, trained in PyTorch and served as NumPy tables. Each reason's share of the score is exact. Readings in poor light count zero.
7. Above the threshold a case opens for a **reviewer**: score, reasons, what to keep in mind, a timeline, and search in the exam policies (by words and by similar wording at once).
8. The decision needs a written reason. The student can **appeal**, and a different reviewer settles it. Proctoring never changes a mark.

![Architecture](docs/architecture/hld.png)

## Results on synthetic sessions

24,000 simulated test sessions, with a threshold set to flag about 2% of honest ones ([report](models/report.json)).

| Model | AUPRC (95% interval) | Violations found | Honest sessions flagged |
|---|---|---|---|
| **Additive model (released)** | 0.677 (0.659 to 0.692) | 47% | 1.7% |
| Hand-written rules | 0.173 (0.164 to 0.183) | 4% | 2.0% |
| Logistic regression | 0.645 (0.628 to 0.660) | 47% | 1.8% |
| Gradient boosting | 0.757 (0.741 to 0.772) | 54% | 1.8% |

Gradient boosting ranks better, but its reasons would only be estimates, and a student can't appeal an estimate. The largest gap in wrongly flagged sessions between simulated groups (light, skin tone, disability, noise, camera, network) is 1.1 percentage points. Training fails if a candidate misses the quality or the fairness limits. The model misses most notes kept off screen and most help by phone. The [model card](models/MODEL_CARD.md) says more.

## Run it

You need Docker with Compose. From this directory:

```bash
docker compose up --build -d --wait
python3 infra/e2e/check_stack.py     # the whole story over the API, a little over a minute
```

Open http://localhost:5173 and choose a demo user in the top right corner. Start as the instructor, then take the exam as a student. The camera works on `localhost` without a certificate. Grafana is at http://localhost:3000 (`admin`, `local-development-only`) with metrics, logs and traces, and alerts arrive in a mailbox at http://localhost:8025.

With a real sign-in through Keycloak, and a password on Kafka:

```bash
docker compose -f docker-compose.yml -f docker-compose.auth.yml up --build -d --wait
```

The users are `student-1`, `student-2`, `instructor-1`, `reviewer-1` and `reviewer-2`, all with the password `local-development-only`.

## Tests

| Part | Tests |
|---|---|
| Exam service, against real MongoDB and Kafka | 79 |
| Gateway | 27 |
| Python risk service, against real MongoDB and Kafka | 164 |
| React app | 218 |

- **Coverage:** each of the four parts has a 99% gate in CI, on lines and on branches. For Python the second one counts lines and branches together. The badges above show the measured figures. The React count leaves out the entry file `main.tsx` and files that hold only types.
- **End to end:** [check_stack.py](infra/e2e/check_stack.py) goes through the whole story over the API, with demo users and again with Keycloak.
- **Browser:** Playwright plays it in Chromium with a fake camera, from the question bank to the appeal, signs in through Keycloak as every role, and checks every page for accessibility ([e2e](frontend/e2e)).
- **Load:** an exam day, an overload with three times the students, and 500 submissions in the same ten seconds. No answer was lost ([results](docs/architecture/deployment.md#load)).
- **Failures:** the main MongoDB server killed, Kafka, the AI service and the policy search cut off. Exams went on every time ([results](docs/architecture/deployment.md#failure-tests)).
- **Security:** CI lists what is in every image and fails on a high or critical weakness that has a fix.
- **Kubernetes:** CI installs the chart in a kind cluster, calls it from outside and tries to get around the network policies.

```bash
make test                                 # the four suites
make check                                # the running stack
make load                                 # the three load tests
make faults                               # stops the stack, starts one with three MongoDB servers and breaks things
make down                                 # stops either of them
```

With the Keycloak stack, put `AUTH=1` in front: `AUTH=1 make check`, `AUTH=1 make load`.

## Not built, and why

- **Identity check:** it needs a provider that may handle identity documents.
- **Live video:** a choice. Pictures of people at home are the data that this platform avoids ([decision 4](docs/architecture/decisions.md)).
- **Locked-down browser:** a web page can't control a computer. That would be a desktop program of its own.
- **Training on real data and a fairness study:** both need students who agreed to it.
- **A run on Databricks:** the [Spark jobs](data-platform/README.md) are written and their logic is tested, but no workspace was available.

[Implementation status](docs/architecture/implementation-status.md) lists how each part was checked, and what to do before real students.

## Find your way

```text
frontend/                React app, on-device measuring, browser tests
services/gateway/        API gateway
services/exam-service/   exam service
src/ai_risk/             Python risk service, training and policy search
models/                  released model, report and model card
policies/                example exam policies for the search
infra/                   MongoDB, Kafka and Keycloak setup; end-to-end, load and failure tests; scan
monitoring/              alerts, dashboards, trace and log collection
deploy/                  Helm chart and cluster test
data-platform/           Databricks jobs
docs/                    contracts, design, decisions, threat model
```

Read on: [system design](docs/architecture/design.md) · [API and events](docs/api-contracts.md) · [decisions](docs/architecture/decisions.md) · [threat model](docs/architecture/threat-model.md) · [configuration and operation](docs/architecture/deployment.md) · [diagrams, with the original target design](docs/architecture/README.md) · [Helm](deploy/README.md) · [lakehouse](data-platform/README.md)

## Author

**Animesh Kumar Dubey** · [GitHub](https://github.com/ani27051982)
