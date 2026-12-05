#!/usr/bin/env bash
set -euo pipefail
bazel test --config=x86_64 --keep_going --nocache_test_results \
  --test_timeout=60 --test_output=errors \
  --build_event_json_file="$RESULT_DIR/events.json" \
  //pkg/state/tests:tests_test 2>&1 | tee "$RESULT_DIR/bazel.log"
