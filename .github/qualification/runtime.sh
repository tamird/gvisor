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
profile='
const cp = require("node:child_process");
const fs = require("node:fs");
const node = process.execPath;
const log = "/tmp/context-v8.log";
const workload = "const vm = require(\"vm\"); function f() { for (let i=0;i<16;i++) vm.createContext({}); setImmediate(f); } f(); setTimeout(() => process.exit(0), 5000);";
const samples = cp.spawnSync(node, ["--no_logfile_per_isolate", "--logfile=" + log, "--prof", "-pe", workload], {encoding:"utf8"});
console.log("record", samples.status, samples.signal, samples.stderr);
const text = cp.spawnSync("objdump", ["-h", node], {encoding:"utf8"}).stdout.split("\n").find((line) => /\s\.text\s/.test(line));
const [, , , vma, , off] = text.trim().split(/\s+/);
const delta = parseInt(off, 16) - parseInt(vma, 16);
console.log("text section", text, delta);
const rows = fs.readFileSync(log, "utf8").split("\n");
const nodeMap = rows.find((line) => line.startsWith("shared-library,") && line.includes("/out/Release/node,"));
console.log("node mapping", nodeMap);
const [, , start, end, slide] = nodeMap.split(",");
const startAddr = Number(start);
const endAddr = Number(end);
const symbolDump = cp.spawnSync("nm", ["-C", "-n", "-S", node], {encoding:"utf8",maxBuffer:64*1024*1024}).stdout;
const symbols = symbolDump.split("\n").map((line) => line.match(/^([0-9a-f]{16}) ([0-9a-f]{16}) [tTwW] (.*)$/)).filter(Boolean)
  .map((m) => ({vma:parseInt(m[1],16), size:parseInt(m[2],16), name:m[3]}));
const nativeTicks=rows.filter((line) => line.startsWith("tick,"))
  .map((line) => Number(line.split(",")[1])).filter((pc) => pc >= startAddr && pc < endAddr);
for (const offset of [delta, 0]) {
  const counts = new Map();
  for (const pc of nativeTicks) {
    const address = pc - startAddr - offset;
    let low=0, high=symbols.length;
    while (low < high) {
      const mid=(low+high)>>1;
      if (symbols[mid].vma <= address) low=mid+1;
      else high=mid;
    }
    const sym=symbols[low-1];
    const name=sym && address < sym.vma+sym.size ? sym.name : "unmapped";
    counts.set(name, 1+(counts.get(name)||0));
  }
  console.log("Offline ELF map", JSON.stringify({offset, ticks:nativeTicks.length,
    top:[...counts].sort((a,b)=>b[1]-a[1]).slice(0,8),
    context:[...counts].filter(([name])=>name.includes("ContextifyContext"))}));
}
const out = cp.spawnSync(node, ["--prof-process",log],{encoding:"utf8", maxBuffer:64*1024*1024});
console.log("processor",out.status,out.signal,out.stdout.split("\n").filter((line)=>/MakeContext|\[C\+\+\]|\[Shared libraries\]/.test(line)).slice(0,16));
'
for tag in "$legacy_tag" "$candidate"; do
  printf 'Map sampled native addresses in %s\n' "$tag"
  docker run --rm --entrypoint /usr/bin/objdump "$tag" -f out/Release/node
  docker run --rm --entrypoint /root/node-v22.2.0/out/Release/node "$tag" -e '
    for (const flags of [[], ["-D"]]) {
      const cp = require("node:child_process");
      const args=["-C", "-n", "-S", ...flags, process.execPath];
      const short=cp.spawnSync("nm",args);
      const full=cp.spawnSync("nm",args,{maxBuffer:64*1024*1024});
      console.log("nm positions",flags,short.error?.code,short.stdout.length,full.stdout.length,
        full.stdout.indexOf(" T node::contextify::ContextifyContext::MakeContext("));
    }'

  docker run --rm --entrypoint /root/node-v22.2.0/out/Release/node "$tag" -e "$profile"
done
