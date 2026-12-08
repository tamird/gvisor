#!/bin/bash
set -euo pipefail

binary=$1
cpu=$(awk '/^Cpus_allowed_list:/ {split($2, first, /[-,]/); print first[1]}' /proc/self/status)
test -n "$cpu"
command -v taskset
test -x "$binary"
sha256sum "$binary"
printf 'pinned CPU: %s\n' "$cpu"
awk '/^Cpus_allowed_list:/ {print}' /proc/self/status
export GOMAXPROCS=1
filter='^Benchmark(Encoding|Decoding)$/^(float32_array|complex64_array)$/^state$'

for pair in {1..6}; do
  labels=(A0 A1)
  if ((pair % 2 == 0)); then
    labels=(A1 A0)
  fi
  for label in "${labels[@]}"; do
    printf 'sample: %s pair %d\n' "$label" "$pair"
    taskset -c "$cpu" "$binary" -test.run='^$' -test.bench="$filter" -test.benchtime=500ms
  done
done
