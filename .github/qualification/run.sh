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
distdir="$stage/distdir"
mkdir "$distdir"
while read -r asset file digest; do
  curl --proto '=https' --proto-redir '=https' -fsSL --max-time 120 \
    -H 'Accept: application/octet-stream' \
    "https://api.github.com/repos/$asset" -o "$distdir/$file"
  printf '%s  %s\n' "$digest" "$distdir/$file" | sha256sum -c -
done <<'ASSETS'
hermeticbuild/hermetic-llvm/releases/assets/732035969 llvm-toolchain-minimal-23.1.2-linux-amd64-musl.tar.zst 08472d6a8e871bb38a425a233dbe974e125e138903a80a3255d12cd6ad137120
hermeticbuild/llvm-redist/releases/assets/580968300 llvm-project-23.1.2.src.tar.zst 271da53a2feb0cb221a9276a14268a3b76ad802c7fc8fb1098291a43b06e4c56
bazel-contrib/bazel-lib/releases/assets/461452315 copy_to_directory-linux_amd64 9ebc1931f0e01f45075cdeb5c2b41bce5f49cd5d2ab69c80c94f069ca15d1d5a
ASSETS
timeout --kill-after=30s 40m make DOCKER_BUILD=false \
  BAZEL_OPTIONS="--distdir=$distdir" \
  RUNTIME=plugin-qualification RUNTIME_DIR="$stage/runtime" \
  TEST_OPTIONS='--nocache_test_results --test_output=all --test_arg=-test.v' \
  plugin-network-tests 2>&1 | tee "$RESULT_DIR/plugin-network.log"
grep -E -- '--- PASS: TestConnectToSelf( |$)' "$RESULT_DIR/plugin-network.log"
