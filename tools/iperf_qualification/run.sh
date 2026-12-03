#!/bin/bash
set -euo pipefail
archive=$(realpath "$1")
bench=$(realpath "$2")
ready=$(realpath "$3")
cd "$BUILD_WORKSPACE_DIRECTORY"
out="$RUNNER_TEMP/bazel-qualification/artifacts/iperf"
work="$RUNNER_TEMP/netip-iperf"
mkdir -p "$out" "$work"
docker ps --format '{{.Names}}' | sort > "$work/original-containers"
make DOCKER_BUILD=false pull-benchmarks_iperf
docker image inspect gvisor.dev/images/benchmarks/iperf:latest --format '{{json .RepoDigests}}' | tee "$out/image.json"
tar -xjf "$archive" -C "$work"
sha256sum "$archive" "$bench" > "$out/products.sha256"
test -x "$work/runsc"
sudo "$work/runsc" install --runtime=systrap --clobber=false --download-sidecars=NEVER --require-sidecars=NEVER -- --platform=systrap --network=sandbox
cleanup() {
    sudo "$work/runsc" uninstall --runtime=systrap && sudo systemctl restart docker
}
trap cleanup EXIT
sudo systemctl restart docker
sudo python3 "$ready" "$out/runtime.json" /etc/docker/daemon.json "systrap=$work/runsc"
lscpu -p=cpu,core,socket > "$out/cpu.csv"
python3 -c 'import os; assert set(range(4)).issubset(os.sched_getaffinity(0))'
for ((pair=0;pair<=12;pair++)); do
    arms=(A B)
    if ((pair % 2)); then arms=(B A); fi
    for arm in "${arms[@]}"; do
        timeout 150 sudo env -i PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin HOME=/root RUNTIME=systrap GOMAXPROCS=4 RUNFILES_DIR="$RUNFILES_DIR" TEST_SRCDIR="$RUNFILES_DIR" TEST_WORKSPACE=_main "$bench" -runtime=systrap -test.run='^$' -test.bench='^BenchmarkIperfOneConnection$' -test.benchtime=1048576x -test.cpu=4 -test.count=1 -test.timeout=140s 2>&1 | tee "$out/$pair-$arm.log"
        test "$(grep -cE '^BenchmarkIperfOneConnection/operation\.(Upload|Download)-4[[:space:]]+1048576[[:space:]].*bandwidth.bytes_per_second' "$out/$pair-$arm.log")" = 2
        docker ps --format '{{.Names}}' | sort | diff - "$work/original-containers"
    done
done
