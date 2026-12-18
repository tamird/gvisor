# Remote execution

`--config=remote` uses BuildBuddy remote execution for compilation and tests.
It requires a BuildBuddy account with remote execution access and an API key.
Install the [BuildBuddy CLI](https://www.buildbuddy.io/cli/) and authenticate
from this repository:

```sh
bb login
```

The CLI saves the selected API key for this repository. Alternatively, supply
`BUILDBUDDY_API_KEY` in the environment, as described in the
[Remote Bazel authentication guide](https://www.buildbuddy.io/docs/remote-bazel/#authorization).

For example, run the native syscall smoke on both worker architectures
in one invocation:

```sh
bb remote --os=linux --arch=amd64 test --config=remote \
  //test/syscalls:uname_test_native \
  //test/syscalls:uname_test_native_arm64
```

The configuration sets the BuildBuddy executor endpoint. The BuildBuddy CLI
and hosted Workflows supply authentication. From other CI systems, pass an
authorized executor credential through Bazel's remote header using the CI
system's secret store. See [BuildBuddy RBE with GitHub Actions][gha] for an
example.

[gha]: https://www.buildbuddy.io/docs/rbe-github-actions/

Bazel selects an execution platform from the AMD64 and ARM64 workers
declared in the build graph. The `_arm64` syscall targets configure
their own binaries and runner for ARM64 and select an ARM64 worker for
the test action. Ordinary targets use the invocation's default target
platform. The hosted workflow uses an AMD64 coordinator. The ARM64 syscall
variants select ARM64 workers from that same invocation.

Compilation and ordinary tests use OCI workers. Native, ptrace and
systrap syscall tests request Firecracker and IPv6 on their test
actions. Per-test properties take precedence over these defaults.
Failed remote actions stay failed instead of falling back to local
execution.

The BuildBuddy workflow starts with `//...`. Its exclusions list the
test families and individual targets that still need hardware, host
setup or preloaded images supplied by Buildkite. New compatible tests
enter the workflow through the normal target pattern.

The remote configuration enables cache chunking and writes detailed timing
profiles, `bazel-remote-grpc.log`, and `execution_log.binpb.zst`. With
`bb remote`, Bazel writes these files on the coordinator. To download the logs
from the invocation, run Bazel in a `bb remote --script` command and point
`--remote_grpc_log` and `--execution_log_compact_file` at files under
`$BUILDBUDDY_ARTIFACTS_DIRECTORY`.

The configuration allows 400 concurrent actions. Coordinator memory and remote
worker capacity still limit the number of actions that can run at once.
