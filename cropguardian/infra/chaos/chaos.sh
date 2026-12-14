#!/usr/bin/env bash
# Chaos drill (Gantt P11; DECISIONS D-056): kill one API replica while k6 read_mix runs against
# the production-reference stack (`make up-prod`: api x3 behind nginx least_conn).
# Pass = k6 thresholds hold (error rate < 1 %) and the killed replica comes back.
# Local stack only; never against a hosted environment.
set -euo pipefail
cd "$(dirname "$0")/../.."

COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)
BASE_URL="${BASE_URL:-https://localhost}"
OUT="runs/chaos/$(date -u +%Y%m%dT%H%M%SZ)"

command -v k6 >/dev/null || { echo "chaos: k6 is not installed"; exit 2; }
case "$BASE_URL" in
  *onrender.com*|*vercel.app*) echo "chaos: refusing to run against $BASE_URL"; exit 2 ;;
esac
replicas=$("${COMPOSE[@]}" ps -q api | wc -l)
[ "$replicas" -ge 2 ] || { echo "chaos: need >= 2 api replicas (make up-prod); found $replicas"; exit 2; }
mkdir -p "$OUT"

echo "chaos: read_mix against $BASE_URL with $replicas api replicas"
BASE_URL="$BASE_URL" HOLD=90s k6 run \
  --summary-export "$OUT/k6-summary.json" tests/load/k6/read_mix.js >"$OUT/k6.log" 2>&1 &
k6_pid=$!

sleep 40
victim=$("${COMPOSE[@]}" ps -q api | head -n 1)
echo "chaos: killing api container ${victim:0:12} at $(date -u +%H:%M:%S)"
docker kill "$victim" >/dev/null
sleep 20
echo "chaos: restarting it"
docker start "$victim" >/dev/null

set +e
wait "$k6_pid"
k6_status=$?
set -e
python3 tests/load/scrub_summary.py "$OUT/k6-summary.json" >/dev/null  # drop session cookies k6 copies in
running=$("${COMPOSE[@]}" ps --status running -q api | wc -l)
printf 'replicas_before=%s\nreplicas_after=%s\nk6_exit=%s\n' "$replicas" "$running" "$k6_status" \
  | tee "$OUT/result.txt"

if [ "$k6_status" -eq 0 ] && [ "$running" -eq "$replicas" ]; then
  echo "chaos: PASS (results in $OUT)"
else
  echo "chaos: FAIL (results in $OUT)"; exit 1
fi
