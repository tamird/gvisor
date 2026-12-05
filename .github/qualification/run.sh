#!/bin/bash
set -euo pipefail

test "${GITHUB_REPOSITORY:-}" = tamird/gvisor
test "${QUAL_ARCH:-}" = amd64
image=docker.io/library/busybox@sha256:f6a95d611e0a8780fabdb2aec43e31275b2720dfefa3e41b16835bfc42454478
docker run --rm "$image" /bin/busybox true
sudo grep -Fx 'docker-default (enforce)' /sys/kernel/security/apparmor/profiles

supplier=ed3d9ff5b368ad93bffa52b91aedece55c0237c2
work="$RUNNER_TEMP/qualification"
src="$work/buildbuddy"
git init --quiet "$src"
git -C "$src" remote add origin https://github.com/tamird/buildbuddy.git
git -C "$src" fetch --no-tags --depth=2 origin "$supplier"
git -C "$src" checkout --quiet --detach FETCH_HEAD
test "$(git -C "$src" rev-parse HEAD)" = "$supplier"
test "$(git -C "$src" show -s --format=%P HEAD)" = f9b36948f3bbc3737aea1ae6c23e545121322022

version=$(cat "$src/.bazelversion")
test "$version" = 9.3.3
bazel="$work/buildbuddy-bazel"
curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 \
  "https://releases.bazel.build/$version/release/bazel-$version-linux-x86_64" -o "$bazel"
printf '%s  %s\n' 24f30faa845410547a4fdeaa8d083e2eb9e95438b996ca76a0102ff8ef171334 "$bazel" | sha256sum -c -
chmod 700 "$bazel"

cat > "$work/run-oci-test" <<'SH'
#!/bin/bash
set -euo pipefail
xml="${XML_OUTPUT_FILE:?}"
privileged_xml="$xml.privileged"
trap 'rm -f -- "$privileged_xml"' EXIT
result=0
sudo -n -E env XML_OUTPUT_FILE="$privileged_xml" "$@" 2>&1 | cat || result=$?
cat "$privileged_xml" > "$xml"
exit "$result"
SH
chmod 700 "$work/run-oci-test"

(
  cd "$src"
  options=(--bes_backend= --verbose_failures)
  timeout 3m "$bazel" build "${options[@]}" //proto:stardoc_output_proto
  timeout 35m "$bazel" test "${options[@]}" --config=tests-docker \
    --strategy=TestRunner=local --nocache_test_results \
    --run_under="$work/run-oci-test" \
    --test_sharding_strategy=disabled --test_timeout=120 --test_output=all \
    --test_filter='^(TestRun|TestCreateExecRemove)$' \
    --build_event_json_file="$RESULT_DIR/provider-events.json" \
    //enterprise/server/remote_execution/containers/ociruntime:ociruntime_test
  cp bazel-testlogs/enterprise/server/remote_execution/containers/ociruntime/ociruntime_test/test.xml \
    "$RESULT_DIR/provider-test.xml"
)
