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
"$bazel" build "${options[@]}" --remote_download_outputs=toplevel "$archive_target" //:release
# Sidecars can execute as an unprivileged user. Keep the whole release
# under a searchable installation path (g3doc/user_guide/install.md).
install_dir=$(sudo mktemp -d /opt/node-runtime-release.XXXXXXXX)
runsc="$install_dir/runsc"
image=gvisor.dev/images/runtimes/nodejs22.2.0:latest
legacy=us-central1-docker.pkg.dev/gvisor-presubmit/gvisor-presubmit-images/runtimes/nodejs22.2.0_x86_64@sha256:68af6d298e743e15b8e8b518393d4dd023dcb8209d718bd9d0fcae66a088006e
legacy_tag=gvisor.dev/images/runtimes/node22-legacy:latest
docker pull "$legacy"
docker tag "$legacy" "$legacy_tag"
docker image inspect --format '{{.Id}} {{json .RepoDigests}}' "$legacy_tag"
runtimes=()
cleanup() {
  for runtime in "${runtimes[@]}"; do
    sudo "$runsc" uninstall --runtime="$runtime" || true
  done
  sudo systemctl reload docker || true
  docker image rm "$image" "$legacy_tag" >/dev/null 2>&1 || true
  sudo rm -rf -- "$install_dir"
}
trap cleanup EXIT
sudo cp -RL bazel-bin/release/. "$install_dir/"
sudo chmod -R u=rwX,go=rX "$install_dir"
sudo -u '#65534' test -x "$install_dir/gvisor-bin/gvisor-sentry-prewarmer"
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
done
archive=$("$bazel" cquery "${options[@]}" --output=files "$archive_target")
test -f "$archive"
docker load --input "$archive"
candidate=$(docker image inspect --format '{{.Id}}' "$image")
printf 'Bazel-built image: %s\n' "$candidate"
scratch=$(mktemp -d "$RUNNER_TEMP/node-nm.XXXXXXXX")
cat > "$scratch/nm.cjs" <<'JS'
const cp = require('node:child_process');
const spawnSync = cp.spawnSync;
cp.spawnSync = (name, args, options) => {
  if (name === 'nm') {
    options = { ...options, maxBuffer: 64 * 1024 * 1024 };
  }
  return spawnSync(name, args, options);
};
JS
chmod a+r "$scratch/nm.cjs"
printf 'Compare complete and default-buffer GNU nm output\n'
for tag in "$legacy_tag" "$candidate"; do
  printf 'GNU nm control image %s\n' "$tag"
  docker run --rm --entrypoint /root/node-v22.2.0/out/Release/node "$tag" -e '
    const cp = require("node:child_process");
    for (const dynamic of [[], ["-D"]]) {
      for (const options of [{}, { maxBuffer: 64 * 1024 * 1024 }]) {
        const r = cp.spawnSync("nm", ["-C", "-n", "-S", ...dynamic, "out/Release/node"], options);
        console.log(JSON.stringify({dynamic, options, status: r.status, error:r.error?.code,
          outputBytes: r.stdout.length, includesMakeContext: r.stdout.includes(" T node::contextify::ContextifyContext::MakeContext(")}));
      }
    }'
done
errors=0
for runtime in runc "${runtimes[@]}"; do
  printf 'Verify cpp-core with the complete GNU nm output on %s\n' "$runtime"
  if ! docker run --rm --runtime "$runtime" \
      -v "$scratch/nm.cjs:/tmp/node-nm-complete.cjs:ro" \
      -e NODE_OPTIONS=--require=/tmp/node-nm-complete.cjs \
      "$candidate" /usr/bin/python3.10 tools/test.py --timeout=70 -p tap \
      tick-processor/test-tick-processor-cpp-core.js; then
    errors=1
  fi
done
rm -rf "$scratch"
exit "$errors"
