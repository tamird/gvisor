#!/usr/bin/env bash
set -euo pipefail

kernel=$(uname -r)
printf 'Kernel %s\n' "$kernel"
IFS=. read -r major minor _ <<< "$kernel"
((major > 6 || (major == 6 && minor >= 3)))
sudo -n unshare --mount --propagation private -- true

bazel test --config="$QUAL_CONFIG" --test_strategy=standalone \
  --test_sharding_strategy=disabled --test_output=all \
  --test_arg=--test_platforms=systrap --test_arg=-test.v \
  --test_filter='^TestIDMappedMountFile$' \
  --run_under="$(dirname "$0")/run-privileged-test.sh" \
  //runsc/container:container_test 2>&1 | tee "$RESULT_DIR/idmapped-file.log"

grep -Eq '^[[:space:]]*--- PASS: TestIDMappedMountFile/systrap \(' "$RESULT_DIR/idmapped-file.log"
grep -Eq '^[[:space:]]*--- PASS: TestIDMappedMountFile/systrap-overlay \(' "$RESULT_DIR/idmapped-file.log"
