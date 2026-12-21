#!/usr/bin/env bash
set -euo pipefail
cd "${BUILD_WORKSPACE_DIRECTORY:?}"
mapfile -d '' -t options < <(python3 -c 'import json,os,sys; sys.stdout.buffer.write(b"".join(x.encode()+b"\0" for x in json.loads(os.environ["QUALIFICATION_BAZEL_OPTIONS_JSON"])))')
bazel="${QUALIFICATION_BAZEL:?}"
catalog="$RUNNER_TEMP/bazel-qualification/artifacts/dependencies.yaml"
mkdir -p "$(dirname "$catalog")"
cp tools/licensecheck/dependencies.yaml "$catalog"
for mode in fetch verify; do
  "$bazel" run "${options[@]}" //tools/licensecheck/main:licensecheck -- \
    "--mode=$mode" "--yaml=$catalog" -- "$bazel" mod --lockfile_mode=off
done
