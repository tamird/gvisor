#!/usr/bin/env bash
set -euo pipefail

docker info --format '{{.ServerVersion}}'
bazel build --lockfile_mode=off --config=x86_64 --jobs=4 \
  //images:runtime_nodejs26_archive //:release
image=gvisor.dev/images/runtimes/nodejs26.15.1:latest
runtime=runsc-node26-qualification
runsc="$PWD/bazel-bin/release/runsc"
installed=false
cleanup() {
  if "$installed"; then
    sudo "$runsc" uninstall --runtime="$runtime"
    sudo systemctl reload docker
  fi
  docker image rm "$image" >/dev/null 2>&1 || true
}
trap cleanup EXIT
docker load --input bazel-bin/images/runtime_nodejs26_load_docker.tar
test "$(docker image inspect "$image" --format '{{.Architecture}}')" = amd64
test "$(docker run --rm --entrypoint /node/out/Release/node "$image" --version)" = v26.15.1
docker image rm "$image"
sudo "$runsc" install --runtime="$runtime" --clobber=false \
  --download-sidecars=never --require-sidecars=never -- --platform=systrap --directfs
installed=true
sudo systemctl reload docker
docker info --format '{{range $name, $_ := .Runtimes}}{{println $name}}{{end}}' | grep -Fx "$runtime"
filters=parallel/test-http-remove-connection-header-persists-connection.js,parallel/test-tls-autoselectfamily-servername.js,parallel/test-http-server-headers-timeout-keepalive.js,parallel/test-http-outgoing-end-cork.js,addons/hello-world/test-worker.js,js-native-api/6_object_wrap/test-object-wrap-ref.js,node-api/test_buffer/test-external-buffer.js,parallel/test-process-config.js,parallel/test-node-run.js
log="$RESULT_DIR/node26-runtime.log"
bazel test --lockfile_mode=off --config=x86_64 --jobs=4 \
  --strategy=TestRunner=local --test_sharding_strategy=disabled \
  --nocache_test_results --test_output=all \
  --test_env="RUNTIME=$runtime" --test_env="RUNTIME_TESTS_FILTER=$filters" \
  //test/runtimes:nodejs26.15.1 2>&1 | tee "$log"
python3 - "$log" "$filters" <<'PY'
import re
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text()
seen = {
    case
    for batch in re.findall(r"Running test case batch: ([^\n]+)", text)
    for case in batch.strip().split(",")
}
expected = set(sys.argv[2].split(","))
assert seen == expected, (seen, expected)
assert "Runtime test image: sha256:" in text
assert "# gvisor-node-skip" not in text
assert not re.search(r"(?im)^ok .*# skip", text)
assert sum(map(int, re.findall(r"PASS: \([^)]+\) (\d+) tests passed", text))) == len(expected)
print(f"Verified {len(expected)} Node.js cases under runsc")
PY

# Run the same suite with both filesystem modes used by Buildkite.
errors=0
for directfs in true false; do
  sudo "$runsc" uninstall --runtime="$runtime"
  sudo "$runsc" install --runtime="$runtime" --clobber=false \
    --download-sidecars=never --require-sidecars=never -- \
    --platform=systrap --watchdog-action=panic --allow-suid \
    --TESTONLY-test-name-env=RUNSC_TEST_NAME "--directfs=$directfs"
  sudo systemctl reload docker
  if ! bazel test --lockfile_mode=off --config=x86_64 --jobs=4 \
    --strategy=TestRunner=local --local_test_jobs=4 --test_timeout=1800 \
    --nocache_test_results --test_output=errors --test_env="RUNTIME=$runtime" \
    //test/runtimes:nodejs26.15.1 2>&1 | tee "$RESULT_DIR/node26-directfs-$directfs.log"; then
    errors=1
  fi
done
exit "$errors"
