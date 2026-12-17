#!/bin/bash
set -euo pipefail

daemon_dir=$(mktemp -d /tmp/gvisor-root-probe.XXXXXXXX)
daemon_pid=
cgroup_driver=${GVISOR_ROOT_CGROUP_DRIVER:-cgroupfs}
cleanup() {
    status=$?
    if ((status != 0)); then
        tail -60 "$TEST_UNDECLARED_OUTPUTS_DIR/dockerd.log" >&2 || true
    fi
    if [[ -n "$daemon_pid" ]]; then
        kill "$daemon_pid" 2>/dev/null || true
        wait "$daemon_pid" || true
    fi
    if mountpoint -q "$daemon_dir/null-netns"; then
        umount -- "$daemon_dir/null-netns"
    fi
    rm -rf -- "$daemon_dir"
}
trap cleanup EXIT

export GVISOR_SIDECAR_BINARIES_DIR="$PWD/release/gvisor-bin"
export DOCKER_HOST="unix://$daemon_dir/docker.sock"
printf '{"runtimes":{"runsc":{"path":"%s","runtimeArgs":["--shared-root=%s"]}},"default-runtime":"runsc","exec-opts":["native.cgroupdriver=%s"]}\n' \
    "$PWD/release/runsc" "$daemon_dir" "$cgroup_driver" > "$daemon_dir/daemon.json"
dockerd --config-file "$daemon_dir/daemon.json" --host "$DOCKER_HOST" \
    --pidfile "$daemon_dir/docker.pid" --data-root "$daemon_dir/data" \
    --exec-root "$daemon_dir/exec" --storage-driver=vfs \
    --iptables=false --ip6tables=false \
    > "$TEST_UNDECLARED_OUTPUTS_DIR/dockerd.log" 2>&1 &
daemon_pid=$!
for ((i=0; i<60; i++)); do
    if docker info --format 'Docker {{.ServerVersion}} {{.DefaultRuntime}} {{.CgroupDriver}}/{{.CgroupVersion}}' 2>/dev/null; then
        break
    fi
    if ! kill -0 "$daemon_pid" 2>/dev/null; then
        cat "$TEST_UNDECLARED_OUTPUTS_DIR/dockerd.log" >&2
        exit 1
    fi
    sleep 1
done
[[ $(docker info --format '{{.DefaultRuntime}}') == runsc ]]
[[ $(docker info --format '{{.CgroupDriver}}') == "$cgroup_driver" ]]
suite=$1
shift
while (($#)) && [[ "$1" != -- ]]; do
    docker load --input "$1"
    shift
done
if (($#)); then
    shift
fi
suite_status=0
"$suite" --config_path="$daemon_dir/daemon.json" --runtime=runsc -test.v "$@" || suite_status=$?
kill "$daemon_pid"
wait "$daemon_pid"
daemon_pid=
exit "$suite_status"
