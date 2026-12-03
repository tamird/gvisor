#!/bin/bash
set -euo pipefail
exec > >(tee "$RESULT_DIR/iperf-preflight.log") 2>&1
test "$QUAL_ARCH" = amd64
sudo -n true
docker version --format '{{.Server.Version}}'
docker info --format '{{json .Runtimes}}'
lscpu -p=cpu,core,socket | grep -v '^#'
python3 -c 'import os; print("allowed CPUs", sorted(os.sched_getaffinity(0))); assert set(range(4)).issubset(os.sched_getaffinity(0))'
timeout 120 make DOCKER_BUILD=false pull-benchmarks_iperf
docker image inspect gvisor.dev/images/benchmarks/iperf:latest --format '{{json .RepoDigests}}'
docker run --rm --cpuset-cpus 0-1 gvisor.dev/images/benchmarks/iperf:latest iperf --version
test -z "$(docker ps -aq)"
