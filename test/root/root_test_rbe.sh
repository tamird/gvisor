#!/bin/bash
# Copyright 2026 The gVisor Authors.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
set -euo pipefail

test_binary="$1"
alpine_archive="$2"
ubuntu_archive="$3"
shift 3

dir="$(mktemp -d "${TEST_TMPDIR:?}/docker.XXXXXX")"
config="$dir/daemon.json"
# The Firecracker guest uses goinit, so select cgroupfs explicitly.
printf '%s\n' '{"exec-opts":["native.cgroupdriver=cgroupfs"]}' >"$config"
"$PWD/release/runsc" install --config_file="$config" --runtime=runsc --experimental=true -- \
    --allow-suid --TESTONLY-test-name-env=RUNSC_TEST_NAME

export DOCKER_HOST="unix://$dir/docker.sock"
dockerd --config-file="$config" --host="$DOCKER_HOST" \
    --data-root="$dir/data" --exec-root="$dir/exec" --pidfile="$dir/docker.pid" \
    --bridge=none --iptables=false --ip6tables=false >"$dir/docker.log" 2>&1 &
daemon_pid=$!
cleanup() {
    local status=$?
    if ((status != 0)); then
        tail -n 80 "$dir/docker.log"
    fi
    if kill -0 "$daemon_pid" 2>/dev/null; then
        kill "$daemon_pid"
        wait "$daemon_pid" || true
    fi
}
trap cleanup EXIT
for ((attempt = 0; attempt < 100; attempt++)); do
    if docker info >/dev/null 2>&1; then
        break
    fi
    kill -0 "$daemon_pid"
    sleep 0.1
done
docker info --format '{{json .Runtimes.runsc}}' | grep -F '"path"'
docker load --input "$alpine_archive"
docker load --input "$ubuntu_archive"
"$test_binary" --runtime=runsc --config_path="$config" -test.v "$@"
