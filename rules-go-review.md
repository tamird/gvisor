# Reviewing rules_go changes from gVisor

17 December 2026 · [Open PRs](https://github.com/bazel-contrib/rules_go/pulls/tamird)

The reviews below describe the original revisions. The published amendments
are [SDK tools](https://github.com/tamird/rules_go/commit/e5c031d996c853f04e391a0ad21fb982875e38bc),
[suites](https://github.com/tamird/rules_go/commit/d96e3b122f4330afcff715bf3d6d0dd91d32e2c1),
[child environments](https://github.com/tamird/rules_go/commit/61ee19a939869fe0738240f0d3f583483b52b85b)
and [target archives](https://github.com/tamird/rules_go/commit/6ba20261f24d2e0168efc1092cc0471f6bc33d38).
The [combined change](https://github.com/tamird/rules_go/commit/a2dbe5b677c10ee8f605099d03deca89b356a2f1)
uses the same archive directory for compile, link and NoGo. The custom
fixture and all 11 builder tests passed together on macOS.

## 4772

[SDK tools](https://github.com/bazel-contrib/rules_go/pull/4772) at
[fa58095f4](https://github.com/bazel-contrib/rules_go/commit/fa58095f412f8c7cde7d588dc1f1e6d4802ecc4c)

### Start with what the consumer needs

[Issue #4535](https://github.com/bazel-contrib/rules_go/issues/4535) asks for
a supported way to depend on SDK commands. Checkescape needs an executable
that can disassemble a target archive. Its target GOROOT may contain only
standard library archives. Replacing that root to make `go tool objdump`
work confuses the SDK that runs the command with the libraries being analyzed.
[Go 1.25](https://go.dev/doc/go1.25#go-command) also builds some tools on demand,
so a private Go cache in each sandbox can repeat compilation for every package.

A dependency can now declare its own requirement.

```starlark
go_sdk = use_extension("@rules_go//go:extensions.bzl", "go_sdk")
go_sdk.tools(names = ["objdump"])
use_repo(go_sdk, "go_sdk_tools")
```

The rule takes `@go_sdk_tools//:objdump` as an executable with `cfg = "exec"`.
The root still selects the SDK. The integration test exercises a dependency
requesting the tool and checks for `library.F` in a Linux ARM64 archive.
That satisfies the issue, so the PR says “Fixes #4535”. It makes no promise
that an arbitrary invocation of `go tool` will work under a partial GOROOT.

### Put each decision where the information exists

A module extension sees module tags. It cannot discover arbitrary future
BUILD uses of a tool and feed them back into SDK repository creation.
[hermetic-llvm's backend registration](https://github.com/hermeticbuild/hermetic-llvm/blob/acf7745359b83f0eb8f31c1d1d81480ebb0d67e2/extensions/llvm.bzl#L255-L261)
suggested collecting requests from participating modules. Sort and deduplicate
them. Mark [development-only uses](https://github.com/hermeticbuild/hermetic-llvm/pull/892)
on a separate `use_extension` call. Bazel ignores the whole development
usage downstream, including any SDK registrations on that proxy. Generate the shared repository only on demand.
An existing SDK named `go_sdk_tools` can keep that name in the no-request
case. A request still needs that name available.

Replace per-command plumbing with a tool map. Keep the individual attributes
at the public custom toolchain boundary. Compilation needs `pack` and baseline
coverage needs `covdata` even with an explicit list of extra tools. An
attribute default disappears when a caller supplies a value. An extension-only
default misses direct repository calls. Add both tools once in
`_sdk_build_file`, with the reason next to the list. These were meaningful
[review findings](https://github.com/bazel-contrib/rules_go/pull/4772#pullrequestreview-6394474379).
A constant used once would separate the list from its explanation.

### Measure the alternatives and state the residual risk

[Fabian suggested](https://github.com/bazel-contrib/rules_go/pull/4772#issuecomment-6597471154)
building additional commands alongside the builder. The original revision
also reuses shipped commands. A [later review](https://github.com/bazel-contrib/rules_go/pull/4772#pullrequestreview-6395294756)
identified a package-loading failure if both `bin` and `pkg/tool` contain
the same command. The amendment builds all requested commands from source.
This removes the lookup and the bootstrap exception. The cache measurements
below justify sharing compilation work. They did not establish any need for
prebuilt discovery.

Ordinary `go_binary` targets would need extra rules for
[cmd/internal and vendored dependencies](https://github.com/bazel-contrib/rules_go/issues/4535#issuecomment-3719534519).
The change to `binary.bzl` lets the existing Unix and Windows bootstrap actions
declare a variable set of outputs instead of duplicating bootstrap logic.

In the [earlier experiment](https://github.com/bazel-contrib/rules_go/pull/4772#issuecomment-6602869919),
objdump compiled 113 packages cold and 18 with a builder-warmed cache on
linux/amd64, with identical binaries. Median cold critical paths over three
darwin/arm64 runs with Bazel 9.3.1 and Go 1.26.7 were 5.86 s by default,
6.94 s with a shared build and 9.53 s with a separate build. Those numbers
compare prototypes. They do not measure the published revision.

A missing command can fail when selected. An existing command that cannot
build can fail the shared bootstrap even when unused. A test-only `cmd/api`
demonstrated this. A separate action isolated it, but passing the warm cache
between actions involved about 83 MiB across 856 files with embedded
timestamps. No supported command reproduced that failure in this investigation.
Keep the shared action and document the cost. Revisit isolation if a supported
command blocks unrelated builds. The LLVM precedent helped with registration.
It supplies no experimental evidence about failure isolation here.

### Apply the same checks to each proposal

* Show one downstream declaration, its resulting action and the observable
  outcome. Check that removing the new wiring makes the test fail.
* Trace execution tools, target data and compatibility paths separately.
  Check direct calls, duplicate requests, omitted values and explicit overrides.
* Test the smallest distinction that could invalidate the design. A passing
  build alone cannot show which archive an analyzer read.
* Explain each touched layer in the commit and live PR description. Update
  setup, examples and reference tables together. Link the request, precedent
  and measurements. Distinguish a demonstrated defect from a plausible cost.

## Self-review of the other open PRs

These findings cover each complete change and its published explanation at
the linked head. They use existing CI results and source inspection. No new
tests ran for this review.

### 4824

[Child command environments](https://github.com/bazel-contrib/rules_go/pull/4824)
· [32634d3a2](https://github.com/bazel-contrib/rules_go/commit/32634d3a21cef94da4a56a173788b3ed7bbc29d6)
· [Buildkite passed](https://buildkite.com/bazel/rules-go-golang/builds/9474)

**Revise before landing.** [checkFlags](https://github.com/bazel-contrib/rules_go/blob/32634d3a21cef94da4a56a173788b3ed7bbc29d6/go/tools/builders/env.go#L90-L105)
now sets an omitted `-goroot` to the execution SDK. Previously a caller could
inherit a target GOROOT and import configuration rejected an absent root.
The new default can silently select the wrong archives. Normal Bazel actions
pass both flags. The SDK-only info and preprofile calls do not establish a
need to change that default globally. I found no broken maintained caller.

Preserve the inherited value when omitted and diagnose a missing target root
where required. With process mutation removed, read inherited values through
Go's environment APIs and append child overrides to `cmd.Environ()`. This
avoids a second platform-aware lookup implementation for parent values.
Pass the linker's synthetic root as a single-command override in
[link.go](https://github.com/bazel-contrib/rules_go/blob/32634d3a21cef94da4a56a173788b3ed7bbc29d6/go/tools/builders/link.go#L232-L237).

The earlier linker restored GOROOT and the builder dispatches one action per
process. Describe the benefit as making command inputs explicit. The current
rationale implies a later command saw a leaked root without showing such a
caller. Test two commands with distinct SDK, target and linker roots. Assert
the second sees the target root and the parent stays unchanged. The cgo
diagnostic fixture alone cannot establish this.

### 4825

[Standard library inputs](https://github.com/bazel-contrib/rules_go/pull/4825)
· [a0fb6b1d5](https://github.com/bazel-contrib/rules_go/commit/a0fb6b1d52fa0bf60bf82370152ff62765829bad)
· [Buildkite failed](https://buildkite.com/bazel/rules-go-golang/builds/9485)

**Strengthen the fixture.** The [custom analyzer](https://github.com/bazel-contrib/rules_go/blob/a0fb6b1d52fa0bf60bf82370152ff62765829bad/tests/core/nogo/custom/custom_test.go#L193-L203)
opens `internal/abi.a` only if the flag is nonempty. Dropping the flag
entirely can pass. A host archive could also satisfy the open. Require a value
in the configured `noerrors` case, select a distinct target architecture and
check its expected install suffix as well as readability. Keep the unconfigured
case working. Show the actual consumer syntax in the docs.

```json
{"foofuncname": {"analyzer_flags": {"stdlib-dir": "${stdlib_dir}"}}}
```

The published revision addresses the [configuration review](https://github.com/bazel-contrib/rules_go/pull/4825#pullrequestreview-6362966044).
File filters belong under `_base` and flags belong under the receiving analyzer.
The action already declares the archives and supplies the mapped target root
and install suffix. Keep the general input map. gVisor's checkconst currently
consumes facts, so this fixture demonstrates the API, not a completed migration.

**Coordinate with #4824.** Both edit the same
[runNogo call and signature](https://github.com/bazel-contrib/rules_go/blob/a0fb6b1d52fa0bf60bf82370152ff62765829bad/go/tools/builders/nogo.go#L95-L105).
When combining them, derive the path once on the environment and share it
between compile and link import configuration and the NoGo method. This
avoids another argument and three copies of the path calculation.

Windows Bazel 8 and 9 failed with access denied in x/sys eventlog
`TestLog` and registry `TestModTimeZeroValue`. The custom fixture passed on
both. [The parent control](https://buildkite.com/bazel/rules-go-golang/builds/9471)
used cached results. A fresh matched run is needed to attribute the failures.

### 4821

[Analyzer suites](https://github.com/bazel-contrib/rules_go/pull/4821)
· [4edec08fc](https://github.com/bazel-contrib/rules_go/commit/4edec08fc96aad80b3a8316805bbc68aa1f2eeb3)
· [Buildkite passed](https://buildkite.com/bazel/rules-go-golang/builds/9428)

The [published stack](https://github.com/bazel-contrib/rules_go/pull/4821#issuecomment-7814428911)
also carries [Sami Jawhar’s ReadFile fix](https://github.com/bazel-contrib/rules_go/pull/4823).
The overlap fixture tests registration. Running the documented suite on a
promoted field assignment under Go 1.27.0 also exercised the file callback.
With x/tools v0.53.0, the analyzer reported the expected embedlit diagnostic.

**Fix the user guide.** The new paragraph describes suites, but
[Setup](https://github.com/bazel-contrib/rules_go/blob/4edec08fc96aad80b3a8316805bbc68aa1f2eeb3/go/nogo.rst#L42-L44)
still sends every library to `deps`. The
[rule table](https://github.com/bazel-contrib/rules_go/blob/4edec08fc96aad80b3a8316805bbc68aa1f2eeb3/go/nogo.rst#L413-L423)
omits `analyzer_suites` and limits configuration to `deps`. A suite-only
library in `deps` generates a reference to a nonexistent `.Analyzer`.
Use [modernize.Suite](https://github.com/golang/tools/blob/v0.51.0/go/analysis/passes/modernize/modernize.go#L31-L57)
as the example. Its unexported members explain why listing individual
analyzers cannot replace the feature.

Keep pointer-based deduplication and first-seen order. The overlap fixture
already exercises this because [analysis.Validate](https://github.com/golang/tools/blob/v0.51.0/go/analysis/validate.go#L103-L110)
rejects duplicate pointers. A small improvement would move the collection
loop into ordinary Go so the generated source only supplies the lists.

### 4826

[Assembly suppressions](https://github.com/bazel-contrib/rules_go/pull/4826)
· [6c1860fda](https://github.com/bazel-contrib/rules_go/commit/6c1860fda98e53e63e77e85f49837dc03a061595)
· [Buildkite passed](https://buildkite.com/bazel/rules-go-golang/builds/9434)

**Keep the implementation.** Assembly files lack a Go AST. Scanning comments
and reusing the directive parser and diagnostic filter keeps policy shared.
The fixture matches [asmdecl](https://github.com/golang/tools/blob/v0.51.0/go/analysis/passes/asmdecl/asmdecl.go#L156-L230)
on lowercase `.s` files and physical line positions. It covers trailing and
standalone directives and an adjacent diagnostic that must survive. An
optional control could put directive-like text inside a block comment before
an unsuppressed line. Keep any change to the shared parser's permissive
`nolint` prefix matching separate.

When combining the NoGo changes, retain both additions to `go/nogo.rst`
from #4821 and #4826 and both fixture checks in `custom_test.go` from #4825
and #4826. Individual mergeability only describes each PR against master.
