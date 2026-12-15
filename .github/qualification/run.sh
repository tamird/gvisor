#!/usr/bin/env bash
set -euo pipefail

test "$(cat /proc/1/comm)" = systemd
test "$(docker info --format '{{.CgroupDriver}} {{.SwapLimit}}')" = 'systemd true'
sudo -n systemctl stop docker.socket docker.service containerd.service
runner=$(dirname "${BASH_SOURCE[0]}")/sudo_test.sh
chmod +x "$runner"
bazel test --keep_going --strategy=TestRunner=local --run_under="$runner" \
  --test_env=GVISOR_ROOT_CGROUP_DRIVER=systemd --test_output=all \
  //images/basic:owned_daemon_preflight
