#!/usr/bin/env bash
set -euo pipefail
for device in /dev/vhost-net /dev/net/tun; do
  if [[ ! -c "$device" ]] || ! sudo -n test -r "$device" || ! sudo -n test -w "$device"; then
    printf 'Plugin test requires a readable and writable %s\n' "$device" >&2
    exit 1
  fi
done
docker info --format '{{.ServerVersion}}'
stage=$(mktemp -d "$RUNNER_TEMP/qualification/plugin-runtime.XXXXXX")
trap 'sudo -n rm -rf -- "$stage"' EXIT
timeout --kill-after=30s 40m make DOCKER_BUILD=false \
  RUNTIME=plugin-qualification RUNTIME_DIR="$stage" \
  TEST_OPTIONS='--nocache_test_results --test_output=all --test_arg=-test.v' \
  plugin-network-tests 2>&1 | tee "$RESULT_DIR/plugin-network.log"
grep -E -- '--- PASS: TestConnectToSelf( |$)' "$RESULT_DIR/plugin-network.log"
