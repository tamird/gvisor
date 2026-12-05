#!/bin/bash
set -euo pipefail

test "${GITHUB_REPOSITORY:-}" = tamird/gvisor
test "${QUAL_ARCH:-}" = amd64
image=docker.io/library/busybox@sha256:f6a95d611e0a8780fabdb2aec43e31275b2720dfefa3e41b16835bfc42454478
docker run --rm "$image" /bin/busybox true
sudo grep -Fx 'docker-default (enforce)' /sys/kernel/security/apparmor/profiles

supplier=e5554a6b849e03d8745be7692702324bda27a3a0
work="$RUNNER_TEMP/qualification"
src="$work/buildbuddy"
sudo git init --quiet "$src"
sudo git -C "$src" remote add origin https://github.com/tamird/buildbuddy.git
sudo git -C "$src" fetch --no-tags --depth=2 origin "$supplier"
sudo git -C "$src" checkout --quiet --detach FETCH_HEAD
test "$(sudo git -C "$src" rev-parse HEAD)" = "$supplier"
test "$(sudo git -C "$src" show -s --format=%P HEAD)" = e6dabacadfb05b00ab505fdb2abfc2acf09d7d9b

version=$(cat "$src/.bazelversion")
test "$version" = 9.3.3
bazel="$work/buildbuddy-bazel"
curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 \
  "https://releases.bazel.build/$version/release/bazel-$version-linux-x86_64" -o "$bazel"
printf '%s  %s\n' 24f30faa845410547a4fdeaa8d083e2eb9e95438b996ca76a0102ff8ef171334 "$bazel" | sha256sum -c -
chmod 700 "$bazel"

(
  cd "$src"
  options=(--bes_backend= --verbose_failures)
  if ! timeout 3m sudo "$bazel" build "${options[@]}" //proto:stardoc_output_proto; then
    options+=(--experimental_output_paths=off)
    timeout 3m sudo "$bazel" build "${options[@]}" --sandbox_debug //proto:stardoc_output_proto
  fi
  timeout 35m sudo "$bazel" test "${options[@]}" --config=tests-docker \
    --strategy=TestRunner=local --nocache_test_results \
    --test_sharding_strategy=disabled --test_timeout=120 --test_output=all \
    --test_filter='^(TestRun|TestCreateExecRemove)$' \
    --build_event_json_file="$RESULT_DIR/provider-events.json" \
    //enterprise/server/remote_execution/containers/ociruntime:ociruntime_test
)
