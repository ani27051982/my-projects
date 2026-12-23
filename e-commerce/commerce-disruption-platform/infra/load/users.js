// Author: Animesh Kumar Dubey
// Forty analysts at work in the console: they look at the queue, open a case and read it again.
// Then three windows each. run_load.py creates the users and sends events through Kafka meanwhile.
import http from 'k6/http';
import { check, sleep } from 'k6';
import { Counter, Trend } from 'k6/metrics';
import { uuidv4 } from './uuid.js';

const CONSOLE = 'http://localhost:3000';
const TOKENS = 'http://localhost:8081/realms/commerce/protocol/openid-connect/token';
const USERS = JSON.parse(open('/results/users.json'));
const seconds = (t) => parseInt(t, 10) * (t.endsWith('m') ? 60 : 1);
const WARMUP = __ENV.WARMUP || '30s';
const NORMAL = __ENV.NORMAL || '3m';
const PEAK = __ENV.PEAK || '1m';

const opened = new Counter('cases_opened');
const other = new Counter('unplanned_answers');
const normal = new Trend('normal_ms', true);
const peak = new Trend('peak_ms', true);

const at = (start, vus, duration, stage) => ({
  executor: 'constant-vus',
  startTime: `${start}s`,
  vus,
  duration,
  exec: 'analyst',
  env: { STAGE: stage },
});
export const options = {
  scenarios: {
    // A JVM is slow in its first seconds, so they are not measured.
    warmup: at(0, 40, WARMUP, 'warmup'),
    normal: at(seconds(WARMUP), 40, NORMAL, 'normal'),
    peak: at(seconds(WARMUP) + seconds(NORMAL), 120, PEAK, 'peak'),
  },
  thresholds: {
    normal_ms: ['p(95)<500'],
    peak_ms: ['p(95)<1500'],
    unplanned_answers: ['count==0'],
  },
};

let session = null;

function token() {
  if (!session) session = { ...USERS[__VU % USERS.length], since: 0 };
  if (Date.now() - session.since > 240000) {
    const body = { grant_type: 'refresh_token', client_id: 'commerce-console', refresh_token: session.refresh };
    const answer = http.post(TOKENS, body, { tags: { name: 'token' } });
    if (answer.status !== 200) throw new Error(`Signing in again failed: ${answer.status} ${answer.body}`);
    session = { refresh: answer.json('refresh_token'), access: answer.json('access_token'), since: Date.now() };
  }
  return session.access;
}

function api(method, path, body, headers = {}) {
  const answer = http.request(method, `${CONSOLE}/api/v1${path}`, body && JSON.stringify(body), {
    headers: { Authorization: `Bearer ${token()}`, 'Content-Type': 'application/json', ...headers },
    tags: { name: `${method} ${path.replace(/case-[^/?]+/, '{id}')}` },
  });
  if (__ENV.STAGE !== 'warmup') (__ENV.STAGE === 'peak' ? peak : normal).add(answer.timings.duration);
  if (!check(answer, { 'planned answer': (r) => r.status === 200 || r.status === 201 })) {
    other.add(1);
    console.error(`${method} ${path}: ${answer.status} ${String(answer.body).slice(0, 200)}`);
  }
  return answer;
}

export function analyst() {
  api('GET', '/cases');
  const summary = `Supplier late (${__ENV.RUN})`;
  const made = api('POST', '/cases', { disruptionType: 'supplier_delay', summary }, { 'Idempotency-Key': uuidv4() });
  if (made.status === 201) {
    opened.add(1);
    const id = made.json('id');
    api('GET', `/cases/${id}`);
    api('GET', `/cases/${id}/events`);
  }
  sleep(1 + Math.random());
}

export function handleSummary(data) {
  const value = (name, stat) => (data.metrics[name] ? data.metrics[name].values[stat] : 0);
  const result = {
    opened: value('cases_opened', 'count'),
    unplanned: value('unplanned_answers', 'count'),
    requests: value('http_reqs', 'count'),
    normal_median_ms: Math.round(value('normal_ms', 'med')),
    normal_p95_ms: Math.round(value('normal_ms', 'p(95)')),
    peak_p95_ms: Math.round(value('peak_ms', 'p(95)')),
  };
  return { stdout: `${JSON.stringify(result, null, 2)}\n`, '/results/summary.json': JSON.stringify(result) };
}
