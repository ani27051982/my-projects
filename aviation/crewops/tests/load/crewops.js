// Author: Animesh Kumar Dubey
// CrewOps under load, always through the api-gateway with a Keycloak token (the way the console calls it):
//   risk_board  controllers reading the risk board and the scenario list (the busiest path)
//   forecast    delay forecasts for a small rotation (delay-forecaster)
//   notam       NOTAM parsing (notam-service and its LLM, or the stand-in)
//   recovery    a scheduler opens a recovery request for a cluster on the board, waits for the solver's plans,
//               and a dispatcher approves the best one that changes something (four eyes, Idempotency-Key)
//
//   k6 run tests/load/crewops.js                         # smoke: one minute, light (what CI runs)
//   k6 run -e PROFILE=normal tests/load/crewops.js       # a normal shift, 5 minutes
//   k6 run -e PROFILE=peak tests/load/crewops.js         # a storm: three times normal, 10 minutes
//   k6 run -e PROFILE=soak tests/load/crewops.js         # normal load for an hour
// Settings: GATEWAY_URL, KEYCLOAK_URL, CREWOPS_DEV_PASSWORD, SUMMARY_FILE. Development realm only: it signs in
// with the test users' password, so it cannot run against production.
//
// Thresholds follow docs/architecture/design.md: recovery plans within 60 s at p95 (the solver's deadline), reads
// that keep the console fast, and fewer than 1% failed requests.
import http from 'k6/http';
import { check, group, sleep } from 'k6';
import { Counter, Rate, Trend } from 'k6/metrics';
import exec from 'k6/execution';
import { adopt, sessionsFor, token } from './lib/auth.js';
import { summaryFiles } from './lib/summary.js';

const GATEWAY = (__ENV.GATEWAY_URL || 'http://localhost:8080').replace(/\/$/, '');
const PROFILE = __ENV.PROFILE || 'smoke';

const timeToOptions = new Trend('recovery_time_to_options_ms', true);
const approvalsApplied = new Counter('recovery_approvals_applied');
const approvalsConflict = new Counter('recovery_approvals_roster_moved');
const plansToApprove = new Counter('recovery_plans_with_changes');
const recoveryOk = new Rate('recovery_completed');
const notamReview = new Rate('notam_routed_to_review');
const degraded = new Counter('gateway_degraded_503');

// Requests per second (or iterations) per profile.
const PROFILES = {
  smoke: { duration: '1m', board: 5, forecast: 2, notam: 2, recoveryVus: 1, recoveryIterations: 2 },
  normal: { duration: '5m', board: 20, forecast: 5, notam: 5, recoveryVus: 2, recoveryIterations: 5 },
  peak: { duration: '10m', board: 60, forecast: 15, notam: 15, recoveryVus: 4, recoveryIterations: 8, ramp: true },
  soak: { duration: '60m', board: 20, forecast: 5, notam: 5, recoveryVus: 2, recoveryIterations: 30 },
};
const P = PROFILES[PROFILE] || PROFILES.smoke;

function rate(name, perSecond, fn) {
  if (P.ramp) {
    return {
      executor: 'ramping-arrival-rate',
      exec: fn,
      startRate: Math.max(1, Math.round(perSecond / 3)),
      timeUnit: '1s',
      preAllocatedVUs: Math.max(5, perSecond),
      maxVUs: perSecond * 4,
      stages: [
        { duration: '2m', target: perSecond },
        { duration: '6m', target: perSecond },
        { duration: '2m', target: Math.max(1, Math.round(perSecond / 3)) },
      ],
      tags: { flow: name },
    };
  }
  return {
    executor: 'constant-arrival-rate',
    exec: fn,
    rate: perSecond,
    timeUnit: '1s',
    duration: P.duration,
    preAllocatedVUs: Math.max(5, perSecond),
    maxVUs: perSecond * 4,
    tags: { flow: name },
  };
}

export const options = {
  scenarios: {
    risk_board: rate('risk_board', P.board, 'riskBoard'),
    forecast: rate('forecast', P.forecast, 'forecast'),
    notam: rate('notam', P.notam, 'notam'),
    recovery: {
      executor: 'per-vu-iterations',
      exec: 'recovery',
      vus: P.recoveryVus,
      iterations: P.recoveryIterations,
      maxDuration: P.duration === '1m' ? '5m' : P.duration,
      tags: { flow: 'recovery' },
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.01'],
    checks: ['rate>0.99'],
    'http_req_duration{name:risk board}': ['p(95)<500', 'p(99)<1500'],
    'http_req_duration{name:scenario list}': ['p(95)<500'],
    'http_req_duration{name:forecast}': ['p(95)<2000'],
    'http_req_duration{name:notam parse}': ['p(95)<3000'],
    'http_req_duration{name:approve}': ['p(95)<2000'],
    recovery_time_to_options_ms: ['p(95)<60000'],
    recovery_completed: ['rate>0.9'],
    // A limit on a metric without samples passes, so a run that never recovered anything must fail here.
    recovery_plans_with_changes: ['count>0'],
    recovery_approvals_applied: ['count>0'],
  },
  summaryTrendStats: ['avg', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
};

function get(path, user, name) {
  return http.get(`${GATEWAY}${path}`, { headers: { Authorization: `Bearer ${token(user)}` }, tags: { name } });
}

function post(path, user, name, body, extra = {}) {
  return http.post(`${GATEWAY}${path}`, JSON.stringify(body), {
    headers: { Authorization: `Bearer ${token(user)}`, 'Content-Type': 'application/json', ...(extra.headers || {}) },
    tags: { name },
    responseCallback: extra.responseCallback,
  });
}

function noteDegraded(res) {
  if (res.status === 503) degraded.add(1);
}

export function setup() {
  const ready = http.get(`${GATEWAY}/actuator/health/readiness`);
  if (ready.status !== 200) throw new Error(`the gateway is not ready: ${ready.status}`);
  // Each test user signs in once here; the virtual users share these tokens (see lib/auth.js).
  const sessions = sessionsFor(['controller-1', 'dispatcher-1', 'scheduler-1']);
  const board = get('/api/v1/risks', 'dispatcher-1', 'risk board');
  const items = board.status === 200 ? board.json('items') || [] : [];
  const clusters = {};
  for (const item of items) {
    (clusters[item.cluster_id] = clusters[item.cluster_id] || { crew_ids: [], risk_ids: [] });
    clusters[item.cluster_id].crew_ids.push(item.crew_id);
    clusters[item.cluster_id].risk_ids.push(item.risk_id);
  }
  const list = Object.entries(clusters).map(([cluster_id, c]) => ({
    cluster_id,
    crew_ids: [...new Set(c.crew_ids)],
    risk_ids: c.risk_ids,
  }));
  if (!list.length) throw new Error('the risk board is empty: replay a day first, or nothing of the recovery flow is tested');
  console.log(`profile ${PROFILE}; risk board run ${board.status === 200 ? board.json('run_id') : '-'}, ${list.length} clusters`);
  return { clusters: list, sessions };
}

export function riskBoard(data) {
  adopt(data.sessions);
  group('risk board', () => {
    const res = get('/api/v1/risks', 'controller-1', 'risk board');
    noteDegraded(res);
    check(res, {
      'risk board 200': (r) => r.status === 200,
      'risk board has items list': (r) => r.status === 200 && Array.isArray(r.json('items')),
    });
    if (Math.random() < 0.3) {
      const list = get('/api/v1/scenarios?limit=20', 'controller-1', 'scenario list');
      check(list, { 'scenario list 200': (r) => r.status === 200 });
    }
  });
}

const AIRPORTS = ['ORD', 'ATL', 'DFW', 'DEN', 'JFK', 'LAX', 'SFO', 'SEA', 'BOS', 'MIA'];

function rotation(seed) {
  const now = Date.now();
  const legs = [];
  let at = now + 30 * 60 * 1000;
  for (let i = 0; i < 4; i++) {
    const origin = AIRPORTS[(seed + i) % AIRPORTS.length];
    const dest = AIRPORTS[(seed + i + 1) % AIRPORTS.length];
    const dep = new Date(at);
    const arr = new Date(at + 150 * 60 * 1000);
    legs.push({
      leg_id: `load-${seed}-${i}`,
      tail_no: `N${100 + (seed % 800)}LD`,
      flight_no: `LD${1000 + seed % 8000 + i}`,
      carrier: 'LD',
      origin,
      dest,
      sched_dep: dep.toISOString(),
      sched_arr: arr.toISOString(),
    });
    at += 200 * 60 * 1000;
  }
  return { as_of: new Date(now).toISOString(), legs };
}

export function forecast(data) {
  adopt(data.sessions);
  const res = post('/forecast', 'dispatcher-1', 'forecast', rotation(exec.scenario.iterationInTest));
  noteDegraded(res);
  check(res, { 'forecast 200': (r) => r.status === 200 });
}

export function notam(data) {
  adopt(data.sessions);
  const n = exec.scenario.iterationInTest;
  const id = `L${String(n % 10000).padStart(4, '0')}/26`;
  const text = `${id} NOTAMN\nQ) KZNY/QMRLC/IV/NBO/A/000/999/4038N07347W005\nA) KJFK B) 2612231400 C) 2612232000\n` +
    `E) RWY 22R/04L CLSD DUE TO MAINT LOAD-${__VU}-${n}`;
  const res = post('/notams/parse', 'dispatcher-1', 'notam parse', { notam_id: id, station: 'KJFK', text });
  noteDegraded(res);
  const ok = check(res, { 'notam parse 200': (r) => r.status === 200 });
  if (ok) notamReview.add(res.json('status') === 'REVIEW');
}

const ACCEPT_409 = { responseCallback: http.expectedStatuses({ min: 200, max: 299 }, 409) };

// crew-ops-api opens a scenario for every cluster on the board by itself, and a cluster has one open scenario at a
// time. So the one that is there is rejected first; the flow then measures a request of its own from the start.
function openScenario(cluster) {
  let opened = null;
  for (let attempt = 0; attempt < 5; attempt++) {
    opened = post('/api/v1/scenarios', 'scheduler-1', 'open scenario', cluster, ACCEPT_409);
    if (opened.status !== 409) return opened;
    const list = get('/api/v1/scenarios?limit=500', 'scheduler-1', 'scenario list');
    const existing = (list.status === 200 ? list.json() : []).find(
      (s) => s.cluster_id === cluster.cluster_id && ['REQUESTED', 'OPTIONS_READY'].includes(s.status),
    );
    if (existing) {
      const path = `/api/v1/scenarios/${encodeURIComponent(existing.scenario_id)}/reject`;
      post(path, 'dispatcher-1', 'reject scenario', { reason: 'load test: opens its own request' }, ACCEPT_409);
    }
  }
  return opened;
}

export function recovery(data) {
  adopt(data.sessions);
  const cluster = data.clusters[(exec.vu.idInTest * 7 + exec.vu.iterationInScenario) % data.clusters.length];
  const opened = openScenario(cluster);
  if (!check(opened, { 'recovery request accepted': (r) => r.status === 201 })) {
    recoveryOk.add(false);
    return;
  }
  const id = encodeURIComponent(opened.json('scenario_id'));
  const started = Date.now();
  let detail = null;
  while (!detail && Date.now() - started < 90 * 1000) {
    sleep(1);
    const res = get(`/api/v1/scenarios/${id}`, 'scheduler-1', 'scenario detail');
    if (res.status === 200 && res.json('scenario.status') !== 'REQUESTED') detail = res.json();
  }
  if (!check(detail, { 'the solver answers within 90 s': (d) => d !== null })) {
    recoveryOk.add(false);
    return;
  }
  timeToOptions.add(Date.now() - started);
  // A plan without changes ("every crew stays legal") is a valid answer, but there is nothing to approve in it.
  const best = (detail.options || []).filter((o) => (o.changes || []).length)
    .sort((a, b) => (a.rank || 99) - (b.rank || 99))[0];
  if (!best) {
    recoveryOk.add(true);
    return;
  }
  plansToApprove.add(1);
  const approved = post(`/api/v1/scenarios/${id}/approve`, 'dispatcher-1', 'approve', { option_id: best.option_id }, {
    headers: { 'Idempotency-Key': `load-${exec.vu.idInTest}-${exec.vu.iterationInScenario}-${Date.now()}` },
    ...ACCEPT_409,
  });
  const applied = approved.status === 200 && approved.json('outcome') === 'APPLIED';
  if (applied) approvalsApplied.add(1);
  if (approved.status === 409) approvalsConflict.add(1); // the roster moved meanwhile: re-solve, never a blind write
  recoveryOk.add(check(approved, { 'approval applied or roster moved': () => applied || approved.status === 409 }));
}

export function handleSummary(data) {
  return summaryFiles(data);
}
