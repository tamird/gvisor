#!/usr/bin/env bash
set -euo pipefail

test "$(cat /proc/1/comm)" = systemd
test "$(stat -fc %T /sys/fs/cgroup)" = cgroup2fs
docker info --format 'Docker {{.ServerVersion}} {{.CgroupDriver}}/{{.CgroupVersion}} swap={{.SwapLimit}}'
test "$(docker info --format '{{.CgroupDriver}} {{.SwapLimit}}')" = 'systemd true'
sudo -n systemd-run --scope --quiet -p MemoryAccounting=yes bash -euc '
  group=$(cut -d: -f3 /proc/self/cgroup)
  test -r "/sys/fs/cgroup${group}/memory.swap.max"
  printf "systemd scope: %s\n" "$group"
  cat "/sys/fs/cgroup${group}/cgroup.controllers"
'
