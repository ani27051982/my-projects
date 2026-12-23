#!/usr/bin/env bash
# Author: Animesh Kumar Dubey
# Runs the load test against the running platform, then proves in the database and at the partners
# that every accepted payout exists once, came to an end, and was never paid twice.
# Usage: infra/load/run.sh <folder with certificates> [folder for results]
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
CERTS="$1"
RESULTS="$(mkdir -p "${2:-/tmp/corridor-load}" && cd "${2:-/tmp/corridor-load}" && pwd)"
PSQL=(docker exec corridor-router-postgres-1 psql -U corridor -d corridor -Atc)

export RUN="Load Test $(date +%s)"
chmod 777 "$RESULTS"
code=0
docker run --rm --network host -e WARMUP -e NORMAL -e PEAK -e RUN -v "$HERE:/load:ro" -v "$RESULTS:/results" \
  grafana/k6:2.4.0 run --quiet /load/payouts.js || code=$?
accepted=$(python3 -c "import json;print(json.load(open('$RESULTS/summary.json'))['accepted'])")

open_payouts=1
for _ in $(seq 60); do
  open_payouts=$("${PSQL[@]}" "SELECT count(*) FROM payouts.payout WHERE beneficiary_name = '$RUN' AND status NOT IN ('COMPLETED','FAILED','REJECTED')")
  [ "$open_payouts" = 0 ] && break
  sleep 2
done
stored=$("${PSQL[@]}" "SELECT count(*) FROM payouts.payout WHERE beneficiary_name = '$RUN'")
twice=$("${PSQL[@]}" "SELECT count(*) FROM (SELECT payout_id FROM payouts.attempt WHERE status = 'SETTLED' GROUP BY payout_id HAVING count(*) > 1) t")
waiting=1
for _ in $(seq 60); do
  waiting=$("${PSQL[@]}" "SELECT count(*) FROM payouts.outbox_event WHERE status = 'PENDING'")
  [ "$waiting" = 0 ] && break
  sleep 2
done
partners=$(curl -s --cacert "$CERTS/ca.pem" --cert "$CERTS/payout-api.pem" --key "$CERTS/payout-api.key" \
  https://localhost:8090/ledger)

echo "accepted by the API: $accepted, stored: $stored, still open: $open_payouts"
echo "settled twice in the database: $twice, events not sent: $waiting"
echo "partners: $partners"
[ "$accepted" = "$stored" ] && [ "$open_payouts" = 0 ] && [ "$twice" = 0 ] && [ "$waiting" = 0 ] \
  && grep -q '"payouts_paid_twice":\[\]' <<<"$partners" || { echo "FAILED: payouts were lost, stuck or paid twice"; exit 1; }
[ "$code" = 0 ] || { echo "FAILED: a k6 threshold was missed"; exit "$code"; }
echo "Load test passed."
