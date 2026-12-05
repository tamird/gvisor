#!/bin/bash
set -euo pipefail

test "${GITHUB_REPOSITORY:-}" = tamird/gvisor
test "${QUAL_ARCH:-}" = amd64
supplier=e5554a6b849e03d8745be7692702324bda27a3a0
work="$RUNNER_TEMP/qualification"
src="$work/buildbuddy"
git init --quiet "$src"
git -C "$src" remote add origin https://github.com/tamird/buildbuddy.git
git -C "$src" fetch --no-tags --depth=2 origin "$supplier"
git -C "$src" checkout --quiet --detach FETCH_HEAD
test "$(git -C "$src" rev-parse HEAD)" = "$supplier"
test "$(git -C "$src" show -s --format=%P HEAD)" = e6dabacadfb05b00ab505fdb2abfc2acf09d7d9b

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
stat -c 'XML owner=%u mode=%a size=%s' "$xml"
exit "$result"
SH
chmod 700 "$work/run-oci-test"

(
  cd "$src"
  options=(--bes_backend= --strategy=TestRunner=local --nocache_test_results --test_output=all)
  target=//server/util/boundedstack:boundedstack_test
  timeout 8m "$bazel" test "${options[@]}" \
    --build_event_json_file="$RESULT_DIR/unprivileged-events.json" "$target"
  timeout 3m "$bazel" test "${options[@]}" --run_under="$work/run-oci-test" \
    --build_event_json_file="$RESULT_DIR/privileged-events.json" "$target"
)
