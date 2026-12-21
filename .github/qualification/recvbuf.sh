#!/usr/bin/env bash
set -euo pipefail
cd "${BUILD_WORKSPACE_DIRECTORY:?}"
source_commit=$(git cat-file -p HEAD | sed -n 's/^parent //p' | head -1)
[[ "$source_commit" =~ ^[0-9a-f]{40}$ ]]
printf 'Qualified gVisor source: %s\n' "$source_commit"
mapfile -d '' -t options < <(python3 -c 'import json,os,sys; sys.stdout.buffer.write(b"".join(x.encode()+b"\0" for x in json.loads(os.environ["QUALIFICATION_BAZEL_OPTIONS_JSON"])))')
"${QUALIFICATION_BAZEL:?}" test "${options[@]}" --strategy=TestRunner=local \
  --local_test_jobs=2 --test_sharding_strategy=disabled --nocache_test_results \
  --test_env=GO_TEST_WRAP_TESTV=1 --test_timeout=360 --test_filter='^TestReduceRecvBuf$' \
  --flaky_test_attempts=1 --runs_per_test=4 --test_output=all \
  //test/packetimpact/tests:tcp_rcv_buf_space_native_test \
  //test/packetimpact/tests:tcp_rcv_buf_space_netstack_test \
  2>&1 | tee "$RUNNER_TEMP/recvbuf.log"
python3 - "$RUNNER_TEMP/recvbuf.log" <<'PY'
import re
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text()
assert len(re.findall(r'(?m)^--- PASS: TestReduceRecvBuf .*$', text)) == 8, 'Expected four real passes on each DUT'
assert not re.search(r'(?m)^--- SKIP: TestReduceRecvBuf ', text)
PY
