set -euo pipefail

image=us-central1-docker.pkg.dev/gvisor-presubmit/gvisor-presubmit-images/default_x86_64@sha256:2e57d91fbce58ed6f9653aa4f976b78ea388305da7cdfb41d1eea1a594e81606
timeout 15m docker run --rm -i -v "$PWD:/workspace:ro" --entrypoint /bin/bash "$image" -s <<'BUILDER'
set -euo pipefail
test "$(uname -m)" = x86_64
test "$(aarch64-linux-gnu-gcc -dumpmachine)" = aarch64-linux-gnu
bazel --version
bazel aquery --config=buildbuddy-cache --config=aarch64 --symlink_prefix=/ --remote_upload_local_results=false --output=jsonproto 'mnemonic("GoToolchainBinaryBuild|Genrule", deps(set(//tools/go_generics //pkg/sentry/platform/systrap/sysmsg:sysmsg_lib)))' > /tmp/actions.json
python3 - <<'PY'
import json
import subprocess
from pathlib import Path
actions = json.loads(Path("/tmp/actions.json").read_text())["actions"]
builders = [a for a in actions if a["mnemonic"] == "GoToolchainBinaryBuild"]
compilers = [a for a in actions if a["mnemonic"] == "Genrule" and "aarch64-linux-gnu-gcc" in " ".join(a["arguments"])]
assert builders and compilers, (len(builders), len(compilers))
output_base = Path(subprocess.check_output(["bazel", "info", "output_base"], text=True).strip())
for action in builders:
    # rules_go writes its builder into the SDK repository it builds from.
    builder = next(Path(arg) for arg in action["arguments"] if arg.endswith("/builder"))
    repo = builder.parts[builder.parts.index("external") + 1]
    go = output_base / "external" / repo / "bin" / "go"
    version = subprocess.check_output([go, "version"], text=True).strip()
    print(version)
    assert version.endswith(" linux/amd64"), version
print(json.dumps({"native_go_builder_actions":len(builders), "arm_cross_compiler_actions":len(compilers)}))
PY
BUILDER
