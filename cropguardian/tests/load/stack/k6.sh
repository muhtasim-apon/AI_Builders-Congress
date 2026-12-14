#!/bin/sh
# Give k6 one source address per virtual farmer. Rate limits are per address and are never raised,
# so many farmers must look like many farmers. Usage: k6.sh <script> <summary name> [k6 args]
set -eu
script="$1"; name="$2"; shift 2
i=1
while [ "$i" -le 200 ]; do
  ip addr add "172.31.250.$i/20" dev eth0
  i=$((i + 1))
done
exec k6 run --quiet --local-ips=172.31.250.1-172.31.250.200 \
  --summary-export "/out/$name.json" "$@" "/scripts/k6/$script.js"
