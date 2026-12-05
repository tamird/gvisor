#!/bin/bash
set -euo pipefail

test "${GITHUB_REPOSITORY:-}" = tamird/gvisor
test "${GITHUB_ACTIONS:-}" = true

# Replay the unchanged host setup from the Do tests workflow.
setup=$(sed -n '/^    - name: Allow unprivileged user namespaces$/,/^    # Exercise the host setup/{s/^        //p;}' .github/workflows/do.yml)
test -n "$setup"
bash -euo pipefail -c "$setup"

timeout 29m bazel test -c opt --keep_going --nocache_test_results \
  --strategy=TestRunner=local --test_output=all \
  --build_event_json_file="$RESULT_DIR/events.json" \
  //test/runsc_do:smoke_tests
