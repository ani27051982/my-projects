// Author: Animesh Kumar Dubey
// handleSummary: the whole end-of-test summary as JSON (CI keeps it as an artifact) and a short table on stdout.
// k6's InfluxDB and Prometheus remote-write outputs are deprecated in k6 2.4, so results leave the run this way.

function ms(value) {
  return value === undefined ? '-' : `${value.toFixed(value < 10 ? 1 : 0)} ms`;
}

export function textSummary(data) {
  const lines = ['', 'CrewOps load test', ''];
  const metrics = data.metrics || {};
  const rows = Object.keys(metrics)
    .filter((name) => name.startsWith('http_req_duration{') || name.endsWith('_ms') || name === 'http_req_duration')
    .sort();
  lines.push('metric'.padEnd(58) + 'p50'.padStart(10) + 'p95'.padStart(10) + 'max'.padStart(10));
  for (const name of rows) {
    const v = metrics[name].values || {};
    lines.push(name.padEnd(58) + ms(v.med).padStart(10) + ms(v['p(95)']).padStart(10) + ms(v.max).padStart(10));
  }
  const failed = metrics.http_req_failed ? metrics.http_req_failed.values.rate : 0;
  const reqs = metrics.http_reqs ? metrics.http_reqs.values.count : 0;
  lines.push('', `requests ${reqs}, failed ${(failed * 100).toFixed(2)}%`);
  const crossed = [];
  for (const [name, metric] of Object.entries(metrics)) {
    for (const [rule, result] of Object.entries(metric.thresholds || {})) {
      if (!result.ok) crossed.push(`${name}: ${rule}`);
    }
  }
  lines.push(crossed.length ? `thresholds crossed:\n  ${crossed.join('\n  ')}` : 'every threshold held', '');
  return lines.join('\n');
}

export function summaryFiles(data) {
  const file = __ENV.SUMMARY_FILE || 'summary.json';
  return { stdout: textSummary(data), [file]: JSON.stringify(data, null, 2) };
}
