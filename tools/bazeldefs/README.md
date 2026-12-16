# Remote execution

`--config=rbe` uses BuildBuddy remote execution for compilation and tests.
It requires a BuildBuddy account with remote execution access and an API key.
Install the [BuildBuddy CLI](https://www.buildbuddy.io/cli/) and authenticate
from this repository:

```sh
bb login
```

The CLI saves the selected API key for this repository. Alternatively, supply
`BUILDBUDDY_API_KEY` in the environment, as described in the
[Remote Bazel authentication guide](https://www.buildbuddy.io/docs/remote-bazel/#authorization).

For example, to run an ordinary unit test and native and systrap syscall tests:

```sh
bb remote --os=linux --arch=amd64 test --config=rbe --config=x86_64 \
  //pkg/atomicbitops:atomicbitops_test \
  //test/syscalls:uname_test_native \
  //test/syscalls:uname_test_runsc_systrap_shared
```

`bb remote` starts Bazel on a hosted coordinator, which supplies the
`buildbuddy_remote_executor` configuration and authentication. The repository
registers its execution platforms through `--config=rbe`, selects pinned
Ubuntu images and uses its declared compiler tools. The configuration is
opt-in; existing CI jobs must select it to use these workers. Remote failures
do not fall back to local execution.

`--config=rbe` prefers AMD64 execution workers; `--config=rbe-arm64` prefers
ARM64 workers. Both register the other architecture for tools that require it
and select a matching Bazel host platform for host-configured actions. These
settings select action execution. Use `--os=linux --arch=amd64` to select the
hosted Bazel coordinator explicitly, including when invoking the CLI from
macOS. Select the target architecture with `--config=x86_64` or
`--config=aarch64`. For example, to run an ordinary unit test on ARM64:

```sh
bb remote --os=linux --arch=amd64 test --config=rbe-arm64 --config=aarch64 \
  //pkg/atomicbitops:atomicbitops_test
```

Compilation and ordinary tests use OCI workers. Native, ptrace and systrap
syscall tests request root inside a Firecracker VM with IPv6 enabled. Explicit
test execution properties take precedence over these defaults. Use explicit
test targets for remote syscall runs. Broad selectors can include KVM and
slimvm tests that need other workers, and tests tagged `local` such as nftables.

The remote configurations enable cache chunking and write detailed timing
profiles, `bazel-remote-grpc.log`, and `execution_log.binpb.zst`. With
`bb remote`, Bazel writes these files on the coordinator. To download the logs
from the invocation, run Bazel in a `bb remote --script` command and point
`--remote_grpc_log` and `--execution_log_compact_file` at files under
`$BUILDBUDDY_ARTIFACTS_DIRECTORY`.

The configuration allows 400 concurrent actions. Coordinator memory and remote
worker capacity still limit the number of actions that can run at once.
