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
timeout --kill-after=10s 120s sudo -n bash test/benchmarks/tcp/tcp_benchmark.sh \
  --no-user-ns --helpers "$helpers" --client --ideal --loss 5 --latency 10 --duration 10 \
  | tee "$RESULT_DIR/throughput.txt"
