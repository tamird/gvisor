# Shared Bazel execution and caching

The optional `buildbuddy` configuration enables remote execution and a shared
action cache. `buildbuddy-cache` enables only the shared cache. Both keep the
repository's target toolchains and architecture configurations.

## Run qualification on BuildBuddy

Dispatch **Bazel qualification** through BuildBuddy's
[ExecuteWorkflow API](https://www.buildbuddy.io/docs/enterprise-api/#executeworkflow).
Use the trusted fork branch and exact commit to test. For a full NoGo run, send
this request with the existing BuildBuddy API credential:

```json
{
  "repo_url": "https://github.com/tamird/gvisor",
  "branch": "qualification/buildbuddy-native-nogo",
  "commit_sha": "REPLACE_WITH_EXACT_COMMIT",
  "action_names": ["Bazel qualification"],
  "async": true,
  "env": {
    "QUALIFICATION_ARCH": "amd64",
    "QUALIFICATION_TARGETS": "//...",
    "QUALIFICATION_SUITE": "nogo"
  }
}
```

The qualification action accepts these environment inputs:

| Input | Value |
| --- | --- |
| `QUALIFICATION_ARCH` | `amd64` or `arm64` |
| `QUALIFICATION_TARGETS` | Space-separated Bazel labels or patterns beginning with `//` |
| `QUALIFICATION_SUITE` | `correctness` for selected targets, or `nogo` with `//...` for the full NoGo corpus |

The workflow runs `bazel test --keep_going` with shared caching and remote test
execution. Use the child Bazel invocation for target results and test logs.
The **Bazel source lint** action runs both repository lint entry points.

For a same-source timing check, **Bazel benchmark repeatability** accepts
`QUALIFICATION_TARGET` and `QUALIFICATION_BENCHMARK` (a Go benchmark regex).
It runs 12 fresh test processes pinned to one CPU on the workflow VM and reuses
remote build outputs. Set `QUALIFICATION_REPETITIONS=1` for a preflight.
Repeatability is workload-specific. Use a controlled before/after comparison
after the workload passes same-source repeatability.

## Run Bazel directly

Build the standard Bazel credential helper once:

```sh
bazel build //tools/buildbuddy:credential_helper
```

Set `BUILDBUDDY_API_KEY_FILE` to a private file containing the existing API key.
Keep the key itself out of Bazel's arguments and environment: Bazel 9.3.1 includes
expanded options and client environment values in its build-event records.

On a configured Linux worker, the initial Go-only integration check is:

```sh
bazel test --keep_going --config=buildbuddy --config=x86_64 \
  --credential_helper="remote.buildbuddy.io=$(realpath bazel-bin/tools/buildbuddy/credential_helper)" \
  --build_event_json_file="$RESULTS/events.json" \
  //tools/buildbuddy:credential_helper_test //pkg/atomicbitops:atomicbitops_test
```

`RESULTS` names the task's temporary result directory. Use `aarch64` in place of
`x86_64` for the ARM64 target configuration. Execution platforms select compatible
workers separately from target toolchains. A successful cross-compile alone does
not establish native ARM64 test execution.

Run the full Nogo gate with:

```sh
bazel test --keep_going --config=buildbuddy --config=x86_64 \
  --credential_helper="remote.buildbuddy.io=$(realpath bazel-bin/tools/buildbuddy/credential_helper)" \
  --test_tag_filters=nogo --build_tests_only --strip=never //...
```

Each Nogo test analyzes both AMD64 and ARM64 through its split transition. One
invocation covers both target architectures; it does not establish native ARM64
host execution.

Both remote execution platforms request `network=off` for localhost-only
networking. The provider controls network isolation; Bazel's local sandbox
network settings do not configure remote workers. Explicit action execution
properties can override the platform request.

Keep correctness results and compiled artifacts cached. For a required fresh
measurement, apply `--nocache_test_results` to the benchmark invocation; keep the
build cache enabled. Controlled before/after measurements remain separate from
the correctness suite.

With `buildbuddy-cache`, native C/C++ actions stay local and out of the remote
cache because the Coral toolchain uses host compiler and sysroot paths. With
`buildbuddy`, native C/C++ actions instead use the pinned execution image and run
remotely without local fallback. Pure Go actions remain eligible for remote
execution and caching.

The initial check above exercises pure Go and the credential helper. Canonical
action-graph inspection and the affected correctness suites must also pass
before the profile is used for the full native and race matrix.
