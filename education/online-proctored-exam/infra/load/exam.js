// Author: Animesh Kumar Dubey
// The k6 side of run_load.py, which prepares the exam and the people and checks the database afterwards.
// PART=day       a class takes exams: start, consent, saves, measurements, submit, result
// PART=overload  three times as many students, while many reviewers reload their lists
// PART=rush      everybody has an exam open and submits within the same ten seconds
import http from 'k6/http';
import { check, sleep } from 'k6';
import exec from 'k6/execution';
import { Counter, Rate, Trend } from 'k6/metrics';

const plan = JSON.parse(open('/results/plan.json'));
const { part, students, reviewers, exam_id: examId, notice } = plan;
const answersSaved = new Counter('answers_saved');
const finished = new Rate('exam_finished');
const listsRefused = new Counter('lists_refused');
const listsAnswered = new Counter('lists_answered');
const answersRefused = new Counter('answers_refused'); // told to wait, sent again
const answerTime = new Trend('answer_time', true);

const scenarios = {
  day: {
    students: { executor: 'per-vu-iterations', exec: 'takeExams', vus: students.length, iterations: plan.exams_each, maxDuration: '5m' },
  },
  overload: {
    students: { executor: 'per-vu-iterations', exec: 'takeExams', vus: students.length, iterations: plan.exams_each, maxDuration: '5m' },
    reviewers: { executor: 'constant-vus', exec: 'reload', vus: reviewers.length, duration: `${plan.reload_seconds}s` },
  },
  rush: {
    students: { executor: 'per-vu-iterations', exec: 'submitTogether', vus: students.length, iterations: 1, maxDuration: '5m' },
  },
}[part];

const limits = {
  day: { 'http_req_duration{name:start}': ['p(95)<500'], 'http_req_duration{name:save}': ['p(95)<300'], 'http_req_duration{name:submit}': ['p(95)<500'] },
  overload: { 'http_req_duration{name:start}': ['p(95)<3000'], 'http_req_duration{name:save}': ['p(95)<1000'], 'http_req_duration{name:submit}': ['p(95)<2000'], lists_refused: ['count>0'] },
  rush: { 'http_req_duration{name:submit}': ['p(95)<3000'] },
}[part];

// "checks" counts an answer that no client should ever get, so one is already too many.
export const options = { scenarios, thresholds: { checks: ['rate==1'], exam_finished: ['rate==1'], ...limits } };

let who; // this virtual person, with a token that is renewed in time

function headers() {
  if (!who.refresh_token) return who.headers;
  if (Date.now() > who.renew_at) {
    const form = { grant_type: 'refresh_token', client_id: 'exam-checks', refresh_token: who.refresh_token };
    const answer = http.post(`${plan.keycloak}/realms/exam/protocol/openid-connect/token`, form, { tags: { name: 'token' } });
    if (!check(answer, { 'the sign-in is renewed': (r) => r.status === 200 })) exec.test.abort('cannot renew a sign-in');
    who = signedIn(answer.json());
  }
  return who.headers;
}

function signedIn(token) {
  return {
    ...who, refresh_token: token.refresh_token, renew_at: Date.now() + (token.expires_in - 30) * 1000,
    headers: { Authorization: `Bearer ${token.access_token}` },
  };
}

/** Every virtual user is one person all the time: the one with the number of its first iteration. */
function person(list) {
  if (!who) {
    who = list[exec.scenario.iterationInTest];
    if (!who) exec.test.abort('more virtual users than people');
    if (who.refresh_token) who.renew_at = 0;
  }
}

/** As the browser does: an answer that says "wait" is waited for, then the same request goes out again. */
function call(name, method, path, body, status, key) {
  const from = Date.now();
  for (let turn = 0; ; turn += 1) {
    const response = http.request(method, plan.api + path, body ? JSON.stringify(body) : null, {
      headers: { 'Content-Type': 'application/json', ...headers(), ...(key ? { 'Idempotency-Key': key } : {}) },
      tags: { name },
    });
    if ((response.status === 429 || response.status === 503) && turn < 20) {
      answersRefused.add(1, { name });
      sleep(Number(response.headers['Retry-After'] || 1) * (0.5 + Math.random()));
      continue;
    }
    if (!check(response, { [`${name} answers ${status}`]: (r) => r.status === status })) {
      throw new Error(`${name}: ${response.status} ${response.body}`);
    }
    answerTime.add(Date.now() - from, { name });
    return response.body ? response.json() : null;
  }
}

function start() {
  const key = `${plan.run}-${part}-${who.id}-${exec.vu.iterationInScenario}`;
  return `/v1/attempts/${call('start', 'POST', `/v1/exams/${examId}/attempts`, null, 201, key).attempt_id}`;
}

function save(attempt, question, answer, sequence) {
  call('save', 'PUT', `${attempt}/answers`, { question_id: question, answer, sequence }, 200);
  answersSaved.add(1);
}

function submit(attempt, typed) {
  const submitted = call('submit', 'POST', `${attempt}/submit`, null, 200);
  check(submitted, { 'the last accepted answers are kept': (r) => r.answers['q-2'] === 'C' && r.answers['q-3'] === typed });
}

export function takeExams() {
  person(students);
  if (exec.vu.iterationInScenario === 0) sleep(Math.random() * 10); // nobody starts in the same second
  let done = false;
  try {
    takeExam();
    done = true;
  } finally {
    finished.add(done);
  }
}

function takeExam() {
  const attempt = start();
  call('consent', 'PUT', `${attempt}/proctor/consent`, { notice_version: notice, camera: true, microphone: false, keystrokes: false }, 200);
  const began = new Date();
  // The text question is saved again while the student types, as the browser does.
  const typed = `Written by ${who.id}`;
  const saves = [['q-1', 'B'], ['q-2', 'A'], ['q-3', 'Wri'], ['q-3', typed.slice(0, 12)], ['q-2', 'C'], ['q-3', typed]];
  saves.forEach(([question, answer], index) => {
    sleep(0.4 + Math.random() * 0.4);
    save(attempt, question, answer, index + 1);
  });
  const measured = {
    focus_loss_count: 0, focus_away_seconds: 0, fullscreen_exit_count: 0, paste_count: 0, network_drop_count: 0,
    camera_seconds: 2, face_missing_seconds: 0, multiple_faces_seconds: 0, gaze_away_seconds: 0.2, low_light_seconds: 0,
    microphone_seconds: 0, voice_seconds: 0, typing_seconds: 0, typing_rhythm_shift: 0,
  };
  call('window', 'POST', `${attempt}/proctor/windows`, { sequence: 1, started_at: began.toISOString(), duration_seconds: 2, ...measured }, 202);
  submit(attempt, typed);
  const result = call('result', 'GET', `${attempt}/result`, null, 200);
  check(result, { 'the written answer waits for a person': (r) => r.status === 'awaiting_marking' });
}

/** Everybody has started and saved well before the common moment. */
export function submitTogether() {
  person(students);
  let done = false;
  try {
    sleep(Math.random() * plan.start_seconds);
    const attempt = start();
    const typed = `Written by ${who.id}`;
    save(attempt, 'q-1', 'B', 1);
    save(attempt, 'q-2', 'C', 2);
    save(attempt, 'q-3', typed, 3);
    const moment = exec.scenario.startTime + (plan.start_seconds + 15) * 1000;
    if (!check(null, { 'ready before the common moment': () => Date.now() < moment })) return;
    if (who.refresh_token) headers();
    sleep((moment - Date.now()) / 1000 + Math.random() * 10);
    submit(attempt, typed);
    done = true;
  } finally {
    finished.add(done);
  }
}

/** A reviewer's page that reloads without a pause. Being told to wait is a fine answer here. */
export function reload() {
  person(reviewers);
  const response = http.get(`${plan.api}/v1/reviews?status=open`, { headers: headers(), tags: { name: 'list' } });
  check(response, { 'a list is shown or refused politely': (r) => r.status === 200 || ((r.status === 429 || r.status === 503) && Boolean(r.headers['Retry-After'])) });
  if (response.status === 200) listsAnswered.add(1);
  if (response.status === 503) listsRefused.add(1);
  sleep(0.2);
}

export function handleSummary(data) {
  const value = (metric, key) => (data.metrics[metric] ? data.metrics[metric].values[key] : 0);
  const summary = {
    requests: value('http_reqs', 'count'), requests_a_second: Math.round(value('http_reqs', 'rate')),
    answers_saved: value('answers_saved', 'count'), told_to_wait: value('answers_refused', 'count'),
    lists_answered: value('lists_answered', 'count'), lists_refused: value('lists_refused', 'count'),
  };
  for (const name of ['start', 'save', 'submit']) {
    summary[`${name}_p95_ms`] = Math.round(value(`http_req_duration{name:${name}}`, 'p(95)'));
  }
  const failed = Object.entries(data.metrics).filter(([, m]) => m.thresholds && Object.values(m.thresholds).some((t) => !t.ok)).map(([name]) => name);
  const wrong = data.root_group.checks.filter((c) => c.fails > 0).map((c) => `${c.name}: ${c.fails}`);
  return { '/results/summary.json': JSON.stringify({ ...summary, failed, wrong }), stdout: `${JSON.stringify({ ...summary, failed, wrong }, null, 2)}\n` };
}
