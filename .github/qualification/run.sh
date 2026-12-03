set -euo pipefail

image=us-central1-docker.pkg.dev/gvisor-presubmit/gvisor-presubmit-images/default_x86_64@sha256:2e57d91fbce58ed6f9653aa4f976b78ea388305da7cdfb41d1eea1a594e81606
docker pull "$image"
df -h "$RESULT_DIR"
timeout 150m docker run --rm -v "$PWD:/workspace:ro" -v "$RESULT_DIR:/results" --entrypoint /bin/bash "$image" -c '
  set -euo pipefail
  nproc
  bazel --version
  TIMEFORMAT="%3R"
  { time bazel test --config=x86_64 --nostamp --strip=never --jobs=8 \
      --keep_going --test_tag_filters=nogo --build_tests_only --symlink_prefix=/ \
      --build_event_json_file=/results/cold-events.json --profile=/results/cold-profile.gz \
      //... > /results/cold.log 2>&1; } 2>/results/cold-wall-seconds.txt
' || { tail -60 "$RESULT_DIR/cold.log"; exit 1; }
tail -4 "$RESULT_DIR/cold.log"
cat "$RESULT_DIR/cold-wall-seconds.txt"
