// Author: Animesh Kumar Dubey
// Load test through the gateway: five merchants send 20 payouts a second together, then 60.
// Each merchant may send 10 a second, so the first stage must be served completely and in time,
// and in the second stage the gateway must turn away what is too much without slowing the rest.
import http from 'k6/http';
import { check } from 'k6';
import { Counter, Trend } from 'k6/metrics';
import { uuidv4 } from './uuid.js';

const API = __ENV.API || 'http://localhost:8088';
const MERCHANTS = 5;
const WARMUP = __ENV.WARMUP || '45s';
const NORMAL = __ENV.NORMAL || '3m';
const seconds = (t) => parseInt(t, 10) * (t.endsWith('m') ? 60 : 1);
const accepted = new Counter('payouts_accepted');
const limited = new Counter('payouts_limited');
const other = new Counter('payouts_other');
const normal = new Trend('normal_load_ms', true);
const warm = new Trend('warmup_ms', true);
const peak = new Trend('peak_accepted_ms', true);

export const options = {
  scenarios: {
    // A JVM is slow in its first seconds. A rollout moves traffic over gradually, and so does this.
    warmup: {
      executor: 'ramping-arrival-rate',
      startRate: 1,
      stages: [{ target: 20, duration: WARMUP }],
      preAllocatedVUs: 60,
      maxVUs: 200,
      exec: 'warmUp',
    },
    normal: {
      startTime: WARMUP,
      executor: 'constant-arrival-rate',
      rate: 20,
      duration: NORMAL,
      preAllocatedVUs: 60,
      maxVUs: 200,
      exec: 'normalLoad',
    },
    peak: {
      executor: 'constant-arrival-rate',
      rate: 60,
      duration: __ENV.PEAK || '1m',
      startTime: `${seconds(WARMUP) + seconds(NORMAL)}s`,
      preAllocatedVUs: 150,
      maxVUs: 400,
      exec: 'peakLoad',
    },
  },
  thresholds: {
    normal_load_ms: ['p(95)<1500'],
    // At three times the load an answer may take as long as the saga waits before it says 202.
    peak_accepted_ms: ['p(95)<3500'],
    payouts_other: ['count==0'],
    'payouts_limited{stage:normal}': ['count==0'],
    'payouts_limited{stage:peak}': ['count>0'],
    dropped_iterations: ['count==0'],
  },
};

const TARGETS = ['EUR', 'USD', 'GBP', 'AED', 'SGD'];

function send(stage, trend) {
  const n = Math.floor(Math.random() * 1e9);
  const response = http.post(
    `${API}/api/v1/payouts`,
    JSON.stringify({
      amount: 50 + (n % 4000),
      sourceCurrency: 'INR',
      targetCurrency: TARGETS[n % TARGETS.length],
      purpose: 'FAMILY',
      beneficiaryName: __ENV.RUN || 'Load Test',
      beneficiaryAccount: `LOAD${n}`,
    }),
    {
      headers: {
        'Content-Type': 'application/json',
        'X-Api-Key': `load-key-${(__ITER + __VU) % MERCHANTS}`,
        'Idempotency-Key': `load-${uuidv4()}`,
      },
      tags: { stage },
    },
  );
  if (response.status === 201 || response.status === 202) {
    accepted.add(1, { stage });
    trend.add(response.timings.duration);
  } else if (response.status === 429) {
    limited.add(1, { stage });
  } else {
    other.add(1, { stage });
    console.error(`${response.status}: ${String(response.body).slice(0, 200)}`);
  }
  check(response, { 'planned answer': (r) => [201, 202, 429].includes(r.status) });
}

export function warmUp() {
  send('warmup', warm);
}

export function normalLoad() {
  send('normal', normal);
}

export function peakLoad() {
  send('peak', peak);
}

export function handleSummary(data) {
  const value = (name, stat) => (data.metrics[name] ? data.metrics[name].values[stat] : 0);
  const result = {
    accepted: value('payouts_accepted', 'count') || 0,
    limited: value('payouts_limited', 'count') || 0,
    other: value('payouts_other', 'count') || 0,
    normal_p95_ms: Math.round(value('normal_load_ms', 'p(95)')),
    normal_median_ms: Math.round(value('normal_load_ms', 'med')),
    peak_p95_ms: Math.round(value('peak_accepted_ms', 'p(95)')),
    thresholds_ok: Object.values(data.metrics).every(
      (m) => !m.thresholds || Object.values(m.thresholds).every((t) => t.ok),
    ),
  };
  return { stdout: `${JSON.stringify(result, null, 2)}\n`, '/results/summary.json': JSON.stringify(result) };
}
