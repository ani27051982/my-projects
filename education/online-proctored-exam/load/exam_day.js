// Author: Animesh Kumar Dubey
// An exam day in small: many students start, save answers, send measurements, submit and read their result.
// k6 run load/exam_day.js     (options: -e BASE_URL=... -e STUDENTS=60 -e DURATION=30s)
// It signs in with the identity headers of the local profile, so it can't run against production.
import http from 'k6/http';
import { check, fail, sleep } from 'k6';
import { Counter, Rate } from 'k6/metrics';

const BASE_URL = __ENV.BASE_URL || 'http://localhost:5173/api';
const STUDENTS = Number(__ENV.STUDENTS || 60);
const answersSaved = new Counter('answers_saved');
const examFinished = new Rate('exam_finished');

export const options = {
  scenarios: {
    students: {
      executor: 'ramping-vus',
      startVUs: 1,
      stages: [
        { duration: '10s', target: STUDENTS },
        { duration: __ENV.DURATION || '30s', target: STUDENTS },
      ],
      gracefulStop: '30s', // everybody who started may finish
    },
  },
  thresholds: {
    checks: ['rate>0.999'],
    exam_finished: ['rate>0.999'],
    http_req_failed: ['rate<0.001'],
    'http_req_duration{name:start}': ['p(95)<500'],
    'http_req_duration{name:save}': ['p(95)<300'],
    'http_req_duration{name:submit}': ['p(95)<500'],
  },
};

const QUESTIONS = [
  { id: 'q-1', prompt: 'Pick B', type: 'multiple_choice', options: ['A', 'B', 'C'], points: 1, correct_option: 'B' },
  { id: 'q-2', prompt: 'Pick C', type: 'multiple_choice', options: ['A', 'B', 'C'], points: 1, correct_option: 'C' },
  { id: 'q-3', prompt: 'Explain', type: 'short_text', options: [], points: 5 },
];

function call(name, method, path, user, role, body, status) {
  const response = http.request(method, BASE_URL + path, body ? JSON.stringify(body) : null, {
    headers: {
      'Content-Type': 'application/json', 'X-Tenant-ID': 'load-test', 'X-User-ID': user, 'X-User-Role': role,
      'Idempotency-Key': `start-${user}`,
    },
    tags: { name },
  });
  if (!check(response, { [`${name} answers ${status}`]: (r) => r.status === status })) {
    fail(`${name}: ${response.status} ${response.body}`);
  }
  return response.body ? response.json() : null;
}

export function setup() {
  const exam = { title: `Load test ${new Date().toISOString()}`, description: '', duration_minutes: 30, max_attempts: 1, proctored: true, questions: QUESTIONS };
  const examId = call('create exam', 'POST', '/v1/exams', 'instructor', 'instructor', exam, 201).exam_id;
  call('publish exam', 'POST', `/v1/exams/${examId}/publish`, 'instructor', 'instructor', null, 200);
  console.log(`exam_id=${examId}`);
  return { examId, notice: call('notice', 'GET', '/v1/proctoring/notice', 'instructor', 'instructor', null, 200).version };
}

export default function (exam) {
  let finished = false;
  try {
    takeExam(exam);
    finished = true;
  } finally {
    examFinished.add(finished);
  }
}

function takeExam({ examId, notice }) {
  const student = `student-${examId}-${__VU}-${__ITER}`;
  const ask = (name, method, path, body, status = 200) => call(name, method, path, student, 'student', body, status);
  const attempt = `/v1/attempts/${ask('start', 'POST', `/v1/exams/${examId}/attempts`, null, 201).attempt_id}`;
  ask('consent', 'PUT', `${attempt}/proctor/consent`, { notice_version: notice, camera: true, microphone: false, keystrokes: false });
  const began = new Date();

  // The text question is saved again while the student types, as the browser does.
  const typed = `Written by ${student}`;
  const saves = [['q-1', 'B'], ['q-2', 'A'], ['q-3', 'Wri'], ['q-3', typed.slice(0, 12)], ['q-2', 'C'], ['q-3', typed]];
  saves.forEach(([question_id, answer], index) => {
    sleep(0.4 + Math.random() * 0.4);
    ask('save', 'PUT', `${attempt}/answers`, { question_id, answer, sequence: index + 1 });
    answersSaved.add(1);
  });

  const measured = {
    focus_loss_count: 0, focus_away_seconds: 0, fullscreen_exit_count: 0, paste_count: 0, network_drop_count: 0,
    camera_seconds: 2, face_missing_seconds: 0, multiple_faces_seconds: 0, gaze_away_seconds: 0.2, low_light_seconds: 0,
    microphone_seconds: 0, voice_seconds: 0, typing_seconds: 0, typing_rhythm_shift: 0,
  };
  ask('window', 'POST', `${attempt}/proctor/windows`, { sequence: 1, started_at: began.toISOString(), duration_seconds: 2, ...measured }, 202);

  const submitted = ask('submit', 'POST', `${attempt}/submit`, null);
  const result = ask('result', 'GET', `${attempt}/result`, null);
  check({ submitted, result }, {
    'the last accepted answers are kept': (r) => r.submitted.answers['q-2'] === 'C' && r.submitted.answers['q-3'] === typed,
    'the written answer waits for a person': (r) => r.result.status === 'awaiting_marking',
  });
}
