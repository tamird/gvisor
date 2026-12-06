#!/usr/bin/env bash
set -euo pipefail
test "$(git rev-parse HEAD)" = "$SOURCE"
exec > >(tee "$RESULT_DIR/netem.log") 2>&1
uname -r
if ! command -v tc || ! command -v iperf3 || ! command -v ethtool || ! command -v lsmod; then
  sudo -n apt-get -qq -o Acquire::Retries=1 update
  sudo -n apt-get -qq -o Acquire::Retries=1 install iproute2 iperf3 ethtool kmod
fi
dpkg-query -W iproute2 iperf3 ethtool kmod
sudo -n modprobe sch_netem
command -v bc || sudo -n apt-get -qq install bc
bazel build //test/benchmarks/tcp:tcp_benchmark
bin=$(bazel info bazel-bin)/test/benchmarks/tcp
helpers=$(mktemp -d "$RUNNER_TEMP/tcp-helpers.XXXXXX")
trap 'rm -f "$helpers/tcp_proxy" "$helpers/nsjoin"; rmdir "$helpers"' EXIT
ln -s "$bin/tcp_proxy_/tcp_proxy" "$helpers/tcp_proxy"
ln -s "$bin/nsjoin" "$helpers/nsjoin"
test -x "$helpers/tcp_proxy"
test -x "$helpers/nsjoin"
for ((pair=1; pair<=24; pair++)); do
  if ((pair % 2)); then order=(A B); else order=(B A); fi
  for arm in "${order[@]}"; do
    log="$RESULT_DIR/$pair-$arm.log"
    timeout --kill-after=10s 120s sudo -n bash test/benchmarks/tcp/tcp_benchmark.sh \
      --no-user-ns --helpers "$helpers" --client --ideal --loss 5 --latency 10 --duration 30 \
      >"$log" 2>&1 || { cat "$log"; exit 1; }
    awk '
      /receiver[[:space:]]*$/ && $(NF-1) == "Mbits/sec" && $(NF-2) ~ /^[0-9]+([.][0-9]+)?$/ {
        printf "BenchmarkTCP/Loss5/Latency10 1 %s Mb/s\n", $(NF-2)
        found=1
        exit
      }
      END { if (!found) exit 1 }
    ' "$log" | tee -a "$RESULT_DIR/$arm.txt"
  done
done
test "$(wc -l <"$RESULT_DIR/A.txt")" -eq 24
test "$(wc -l <"$RESULT_DIR/B.txt")" -eq 24
