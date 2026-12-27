#!/usr/bin/env bash
# Author: Animesh Kumar Dubey
#
# End to end on one machine without building service images: the infrastructure runs in Docker Compose, the four
# Java services run from their jars and the seven Python services run with `crewops serve`, all as host processes
# pointing at Compose's localhost ports. Then replay_day.py replays a storm day through ingest-service and follows
# it to an approved roster change. Every process this script starts is stopped by PID at the end, and the Compose
# stack is removed with its volumes (KEEP_STACK=1 keeps both running for a look around).
#
#   tests/e2e/run_local.sh                      # output also goes to tests/e2e/last-local-run.txt
#
# Needs: Docker with Compose, Java 25 (JAVA25_HOME), the jars from `mvn -q -DskipTests package` in services/java,
# and the Python services installed in a virtual environment (VENV, default /home/user/cvenv).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT="$(cd "$HERE/../.." && pwd)"
COMPOSE_DIR="$PROJECT/deploy/compose"
JAVA_DIR="$PROJECT/services/java"
VENV="${VENV:-/home/user/cvenv}"
JAVA25_HOME="${JAVA25_HOME:-/usr/lib/jvm/java-25-openjdk-amd64}"
RUN_DIR="${RUN_DIR:-$(mktemp -d /tmp/crewops-e2e.XXXXXX)}"
OUT="${OUT:-$HERE/last-local-run.txt}"
REPLAY_SPEED="${REPLAY_SPEED:-60}"
mkdir -p "$RUN_DIR/logs" "$RUN_DIR/lake"
PIDS=()
declare -A PID_OF=()
exec > >(tee "$OUT") 2>&1
echo "# Author: Animesh Kumar Dubey. Output of tests/e2e/run_local.sh, $(date -u +%Y-%m-%d)."

log() { printf '%s  %s\n' "$(date -u +%H:%M:%S)" "$*"; }

cleanup() {
  local status=$?
  if [ "${KEEP_STACK:-0}" = "1" ]; then
    log "KEEP_STACK=1: leaving processes ${PIDS[*]:-} and the Compose stack running (logs in $RUN_DIR/logs)"
    exit "$status"
  fi
  log "stopping ${#PIDS[@]} host processes"
  for pid in "${PIDS[@]:-}"; do
    [ -n "$pid" ] && kill "$pid" 2>/dev/null || true
  done
  for pid in "${PIDS[@]:-}"; do
    [ -n "$pid" ] && { timeout 30 tail --pid="$pid" -f /dev/null 2>/dev/null || kill -9 "$pid" 2>/dev/null || true; }
  done
  log "removing the Compose stack and its volumes"
  (cd "$COMPOSE_DIR" && docker compose down -v --remove-orphans >/dev/null 2>&1) || true
  exit "$status"
}
trap cleanup EXIT INT TERM

wait_http() {  # name url seconds
  local name="$1" url="$2" until=$((SECONDS + ${3:-240})) pid="${PID_OF[$1]:-}"
  while [ $SECONDS -lt $until ]; do
    if curl -fs -o /dev/null "$url"; then log "$name ready"; return 0; fi
    if [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; then log "$name exited"; break; fi
    sleep 2
  done
  log "$name not ready at $url; last log lines:"; tail -n 40 "$RUN_DIR/logs/$name.log" || true
  return 1
}

# ---- infrastructure ------------------------------------------------------------------------------
log "starting the infrastructure in Compose (PostgreSQL, MongoDB, Redis, Redpanda, Keycloak)"
cd "$COMPOSE_DIR"
docker compose up -d --wait --wait-timeout 300 postgres mongo redis redpanda keycloak
docker compose up --no-log-prefix network-migrate kafka-topics | grep -E "created|present|exists|TOPIC" | tail -n 3 || true
for job in network-migrate kafka-topics; do
  code="$(docker inspect -f '{{.State.ExitCode}}' "$(docker compose ps -a -q "$job")")"
  [ "$code" = "0" ] || { log "$job failed with exit code $code"; exit 1; }
done
log "infrastructure ready; topics and the network schema created"

# ---- services as host processes --------------------------------------------------------------------
common_java=(
  DB_URL=jdbc:postgresql://localhost:5432/crewops DB_USER=crewops DB_PASSWORD=crewops
  REDIS_HOST=localhost REDIS_PORT=6379 KAFKA_BOOTSTRAP=localhost:19092
  OIDC_ISSUER_URI=http://localhost:8180/realms/crewops
  SERVICE_TOKEN="${SERVICE_TOKEN:-dev-only-service-token}" ROSTER_AUTH_MODE=SERVICE_TOKEN SERVICE_TOKEN_ENABLED=true
  OTEL_EXPORT_ENABLED=false SPRING_DATA_REDIS_TIMEOUT=1s SPRING_DATA_REDIS_CONNECT_TIMEOUT=1s
)
start_java() {  # name port extra-env...
  local name="$1" port="$2"; shift 2
  local jar; jar="$(ls "$JAVA_DIR/$name"/target/"$name"-*.jar | grep -v -- '-tests.jar' | head -n 1)"
  env "${common_java[@]}" PORT="$port" "$@" \
    "$JAVA25_HOME/bin/java" -Xmx512m -XX:+UseSerialGC -jar "$jar" >"$RUN_DIR/logs/$name.log" 2>&1 &
  PIDS+=($!)
  PID_OF[$name]=$!
  log "started $name (pid $!) on $port"
}
common_python=(
  KAFKA_BOOTSTRAP=localhost:19092 REDIS_URL=redis://localhost:6379/0
  POSTGRES_DSN=postgresql://crewops:crewops@localhost:5432/crewops MONGO_URL=mongodb://localhost:27017/crewops
  LAKE_URI="$RUN_DIR/lake" SNAPSHOT_EVERY="${SNAPSHOT_EVERY:-30s}" HORIZON_HOURS=6 PATHS=2000 SOLVE_DEADLINE=60
  OIDC_ISSUER_URI=http://localhost:8180/realms/crewops
  RISK_DEBOUNCE_S=3 BRIEFING_DEBOUNCE_S=10 METAR_URL= LLM_MODEL=stand-in LOG_LEVEL=info
)
start_python() {  # name port
  local name="$1" port="$2"
  env -u OTEL_EXPORTER_OTLP_ENDPOINT "${common_python[@]}" PORT="$port" \
    "$VENV/bin/crewops" serve "$name" >"$RUN_DIR/logs/$name.log" 2>&1 &
  PIDS+=($!)
  PID_OF[$name]=$!
  log "started $name (pid $!) on $port"
}

start_java roster-service 8082
wait_http roster-service http://localhost:8082/actuator/health/readiness 240
start_java crew-ops-api 8081 ROSTER_SERVICE_URL=http://localhost:8082 MLFLOW_URL=http://localhost:5000
start_java notification-service 8083 MONGO_URI=mongodb://localhost:27017/crewops
start_java api-gateway 8080 CREW_OPS_API_URI=http://localhost:8081 DELAY_FORECASTER_URI=http://localhost:8091 \
  RISK_ENGINE_URI=http://localhost:8092 NOTAM_SERVICE_URI=http://localhost:8094 \
  BRIEFING_SERVICE_URI=http://localhost:8095 NOTIFICATION_SERVICE_URI=http://localhost:8083
start_python ingest 8090
start_python graph-builder 8096
start_python forecaster 8091
start_python risk 8092
start_python solver 8093
start_python notam 8094
start_python briefing 8095

for svc in "crew-ops-api 8081" "notification-service 8083" "api-gateway 8080"; do
  set -- $svc; wait_http "$1" "http://localhost:$2/actuator/health/readiness" 240
done
for svc in "ingest 8090" "graph-builder 8096" "forecaster 8091" "risk 8092" "solver 8093" "notam 8094" "briefing 8095"; do
  set -- $svc; wait_http "$1" "http://localhost:$2/health/ready" 240
done
log "all 11 services ready; consumer groups:"
docker compose exec -T redpanda rpk group list 2>/dev/null | sed 's/^/    /' || true

# ---- the end-to-end check ---------------------------------------------------------------------------
log "running replay_day.py (replay speed ${REPLAY_SPEED}x, snapshots every ${SNAPSHOT_EVERY:-30s})"
set +e
GATEWAY_URL=http://localhost:8080 KEYCLOAK_URL=http://localhost:8180 COMPOSE_DIR="$COMPOSE_DIR" \
  E2E_REPLAY_URL=http://localhost:8090/replay REPLAY_SPEED="$REPLAY_SPEED" \
  E2E_SEED_CMD="$VENV/bin/crewops roster seed --reset --dsn postgresql://crewops:crewops@localhost:5432/crewops" \
  E2E_TIMEOUT="${E2E_TIMEOUT:-900}" E2E_POLL="${E2E_POLL:-3}" \
  python3 "$HERE/replay_day.py"
result=$?
set -e
log "replay_day.py finished with exit code $result"
log "consumer groups after the run:"
docker compose exec -T redpanda rpk group list 2>/dev/null | sed 's/^/    /' || true
exit "$result"
