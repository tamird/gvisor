#!/usr/bin/env bash
set -euo pipefail
bazel build --lockfile_mode=off --config="$QUAL_CONFIG" //images:runtime_nodejs26_archive
image=gvisor.dev/images/runtimes/nodejs26.15.1:latest
trap 'docker image rm "$image" >/dev/null 2>&1 || true' EXIT
docker load --input bazel-bin/images/runtime_nodejs26_load_docker.tar
test "$(docker image inspect "$image" --format '{{.Architecture}}')" = "$QUAL_ARCH"
test "$(docker run --rm --entrypoint /node/out/Release/node "$image" --version)" = v26.15.1
docker run --rm "$image" /usr/bin/python3 tools/test.py --exact-tests --progress=tap \
  parallel/test-process-config.js addons/hello-world/test-worker.js \
  js-native-api/6_object_wrap/test-object-wrap-ref.js node-api/test_buffer/test-external-buffer.js \
  2>&1 | tee "$RESULT_DIR/node26-archive-tests.log"
python3 - "$RESULT_DIR/node26-archive-tests.log" <<'PY'
import re
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text()
assert '# gvisor-node-skip' not in text
assert not re.search(r'(?im)^ok .*# skip', text)
assert len(re.findall(r'(?m)^ok \d+ ', text)) == 4
PY
