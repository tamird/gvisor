#!/usr/bin/env bash
set -euo pipefail
cd "${BUILD_WORKSPACE_DIRECTORY:?}"
source_commit=$(git cat-file -p HEAD | sed -n "s/^parent //p" | head -1)
[[ "$source_commit" =~ ^[0-9a-f]{40}$ ]]
printf 'Qualified gVisor source: %s\n' "$source_commit"
mapfile -d '' -t options < <(python3 -c 'import json,os,sys; sys.stdout.buffer.write(b"".join(x.encode()+b"\0" for x in json.loads(os.environ["QUALIFICATION_BAZEL_OPTIONS_JSON"])))')
bazel=${QUALIFICATION_BAZEL:?}
archive_target=//images/runtimes/nodejs22.2.0:node_archive
runtime_target=//test/runtimes:nodejs22.2.0
support=images/runtimes/nodejs22.2.0/runtime_test_support
"$bazel" build "${options[@]}" --remote_download_outputs=toplevel "//${support%/*}:${support##*/}"
python3 - "bazel-bin/$support.tar" <<'PY'
from pathlib import PurePosixPath
import sys
import tarfile

with tarfile.open(sys.argv[1]) as archive:
    members = {str(PurePosixPath(member.name)): member for member in archive}
assert all(not name.startswith(("lib/", "lib64/", "var/lib/dpkg/"))
           for name in members)
for tool in ("nm", "objdump"):
    assert members[f"usr/bin/x86_64-linux-gnu-{tool}"].isfile()
fixture = "root/node-v22.2.0/test/fixtures/wasi/subdir"
assert not any(str(path) in members for path in PurePosixPath(fixture).parents if str(path) != ".")
assert members[fixture].isdir()
assert not any(name.startswith(fixture + "/") for name in members)
print("Verified GNU tools and the empty WASI fixture in a separate layer")
PY
context_target=//images/runtimes/nodejs22.2.0:node_context
"$bazel" build "${options[@]}" --remote_download_outputs=toplevel "$archive_target" "$context_target" //:release
python3 - bazel-bin/images/runtimes/nodejs22.2.0/node_context.tar <<'CONTEXT'
from pathlib import PurePosixPath
import sys
import tarfile

expected = PurePosixPath("images/runtimes/nodejs22.2.0/image.tar")
with tarfile.open(sys.argv[1], mode="r|*") as wrapper:
    files = [PurePosixPath(member.name) for member in wrapper if member.isfile()]
if files != [expected]:
    raise SystemExit(f"unexpected image context files: {files}")
print(f"Verified Make publishing context contains {expected}")
CONTEXT
"$bazel" test "${options[@]}" --test_output=errors //tools/licensecheck:licensecheck_test //pkg/test/dockerutil:profile_test
# Sidecars can execute as an unprivileged user. Keep the whole release
# under a searchable installation path (g3doc/user_guide/install.md).
install_dir=$(sudo mktemp -d /opt/node-runtime-release.XXXXXXXX)
runsc="$install_dir/runsc"
image=gvisor.dev/images/runtimes/nodejs22.2.0:latest
runtimes=()
cleanup() {
  for runtime in "${runtimes[@]}"; do
    sudo "$runsc" uninstall --runtime="$runtime" || true
  done
  sudo systemctl reload docker || true
  docker image rm "$image" >/dev/null 2>&1 || true
  sudo rm -rf -- "$install_dir"
}
trap cleanup EXIT
sudo cp -RL bazel-bin/release/. "$install_dir/"
sudo chmod -R u=rwX,go=rX "$install_dir"
sudo -u '#65534' test -x "$install_dir/gvisor-bin/gvisor-sentry-prewarmer"
filters=embedding/test-embedding.js,addons/hello-world/test-worker.js,js-native-api/6_object_wrap/test-object-wrap-ref.js,parallel/test-http-outgoing-end-cork.js,parallel/test-http-remove-connection-header-persists-connection.js,parallel/test-http-server-headers-timeout-keepalive.js,parallel/test-tls-autoselectfamily-servername.js,wasi/test-wasi.js,tick-processor/test-tick-processor-cpp-core.js,tick-processor/test-tick-processor-unknown.js
errors=0
for directfs in true false; do
  runtime="runsc-node22-$directfs"
  sudo "$runsc" install --runtime="$runtime" --clobber=false \
    --download-sidecars=never --require-sidecars=never -- \
    --platform=systrap --watchdog-action=panic --allow-suid \
    --TESTONLY-test-name-env=RUNSC_TEST_NAME "--directfs=$directfs"
  runtimes+=("$runtime")
done
sudo systemctl restart docker
for runtime in "${runtimes[@]}"; do
  docker info --format '{{range $name, $_ := .Runtimes}}{{println $name}}{{end}}' | grep -Fx "$runtime"
  directfs=${runtime##*-}
  echo "Verifying Node runtime cases with directfs=$directfs"
  log="$RUNNER_TEMP/node22-smoke-$directfs.log"
  smoke_failed=0
  if ! "$bazel" test "${options[@]}" --strategy=TestRunner=local \
    --test_sharding_strategy=explicit --local_test_jobs=4 --nocache_test_results --test_output=all \
    --test_env="RUNTIME=$runtime" --test_env="RUNTIME_TESTS_FILTER=$filters" \
    "$runtime_target" 2>&1 | tee "$log"; then
    smoke_failed=1
  fi
  if image_id=$(docker image inspect --format '{{.Id}}' "$image"); then
    docker run --rm --entrypoint /usr/bin/x86_64-linux-gnu-objdump "$image_id" \
      -f out/Release/node
  fi
  if [[ "$smoke_failed" != 0 ]]; then
    errors=1
    continue
  fi
  if ! python3 - "$log" "$filters" <<'PY'
from pathlib import Path
import re
import sys

text = Path(sys.argv[1]).read_text()
expected = set(sys.argv[2].split(','))
passed = set()
batch = None
for line in text.splitlines():
    if 'Running test case batch: ' in line:
        assert batch is None, batch
        batch = set(line.split('Running test case batch: ', 1)[1].split(','))
    elif match := re.fullmatch(r'PASS: \(.*\) (\d+) tests passed', line):
        assert batch is not None and len(batch) == int(match[1]), (batch, line)
        passed.update(batch)
        batch = None
    elif line.startswith('===='):
        assert batch is None, batch
assert re.search(r'Runtime test image: sha256:[0-9a-f]{64}', text)
assert expected == passed, (expected - passed, passed - expected)
print(f'Verified {len(passed)} cases including embedding, native addons, WASI and profiling')
PY
  then
    errors=1
    continue
  fi
  image_id=$(docker image inspect --format '{{.Id}}' "$image")
  docker run --rm --entrypoint /usr/bin/x86_64-linux-gnu-objdump "$image_id" \
    -f out/Release/node | grep -E 'DYNAMIC'
  printf 'Verified position-independent image %s\n' "$image_id"
  if ! "$bazel" test "${options[@]}" --strategy=TestRunner=local \
    --test_sharding_strategy=explicit --local_test_jobs=4 --test_timeout=1800 --nocache_test_results --test_output=errors \
    --test_env="RUNTIME=$runtime" "$runtime_target"; then
    errors=1
  else
    printf 'Full Node suite passed with directfs=%s\n' "$directfs"
  fi
done
exit "$errors"
