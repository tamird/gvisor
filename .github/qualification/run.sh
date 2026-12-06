#!/bin/bash
set -euo pipefail

test "${GITHUB_REPOSITORY:-}" = tamird/gvisor
test "${QUAL_ARCH:-}" = amd64
image=docker.io/library/busybox@sha256:f6a95d611e0a8780fabdb2aec43e31275b2720dfefa3e41b16835bfc42454478
docker run --rm "$image" /bin/busybox true
sudo grep -Fx 'docker-default (enforce)' /sys/kernel/security/apparmor/profiles

test "$(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns)" = 1
bazel build --config=x86_64 //:release
release=$(realpath bazel-bin/release)
test -x "$release/runsc"

supplier=91a19c5c149cb8ce4c79242830fdca8354de8f76
work="$RUNNER_TEMP/qualification"
src="$work/buildbuddy"
sudo git init --quiet "$src"
sudo git -C "$src" remote add origin https://github.com/tamird/buildbuddy.git
sudo git -C "$src" fetch --no-tags --depth=2 origin "$supplier"
sudo git -C "$src" checkout --quiet --detach FETCH_HEAD
test "$(sudo git -C "$src" rev-parse HEAD)" = "$supplier"
test "$(sudo git -C "$src" show -s --format=%P HEAD)" = 1c60760e5e536fc3cef39f076c20e4e0f6bd4b3d

version=$(cat "$src/.bazelversion")
test "$version" = 9.3.3
bazel="$work/buildbuddy-bazel"
curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 \
  "https://releases.bazel.build/$version/release/bazel-$version-linux-x86_64" -o "$bazel"
printf '%s  %s\n' 24f30faa845410547a4fdeaa8d083e2eb9e95438b996ca76a0102ff8ef171334 "$bazel" | sha256sum -c -
chmod 700 "$bazel"
crun="$work/crun"
curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 \
  https://github.com/containers/crun/releases/download/1.31/crun-1.31-linux-amd64 -o "$crun"
printf '%s  %s\n' 8cacae171bb0e5f9e275adac2eeb2c6ec8c69fdedff7b008eadd8cdd25b0d349 "$crun" | sha256sum -c -
chmod 700 "$crun"
since=$(date --iso-8601=seconds)
set +e

(
  cd "$src"
  timeout 35m sudo "$bazel" test --config=tests-docker --bes_backend= \
    --strategy=TestRunner=local --nocache_test_results \
    --test_sharding_strategy=disabled --test_timeout=120 --test_output=all \
    --test_filter='^TestRun$' --test_env="PILOT_RUNSC_RELEASE=$release" --test_env="PILOT_CRUN=$crun" \
    --build_event_json_file="$RESULT_DIR/provider-events.json" \
    //enterprise/server/remote_execution/containers/ociruntime:ociruntime_test
 ) 2>&1 | tee "$RESULT_DIR/rootless-provider.log"
probe_exit=${PIPESTATUS[0]}
set -e
sudo journalctl -k --since "$since" --grep '(apparmor="DENIED"|SECCOMP)' --no-pager > "$RESULT_DIR/rootless-provider-audit.log" || true
exit "$probe_exit"
