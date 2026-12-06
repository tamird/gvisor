# Extended "nogo" analysis

## Decommissioning this package

gVisor is moving its analyzers to [rules_go NoGo][rules-go-nogo]. The
[first group of source checks](BUILD) already runs as part of Bazel validation
when building or testing a Go target. The aspect still runs the checks that
need inputs or validation scope beyond what the native configuration provides.

## Why this package exists

This package provides a build aspect that runs NoGo analysis. The default
gVisor `go_binary` and `go_library` rules apply it to relevant libraries.

It exists for several reasons.

*   The original rules_go NoGo could analyze Go source but could not inspect
    the generated binary. Checkescape uses the compiled code to confirm which
    calls the compiler emitted. [The package-archive proposal][package-archive]
    would supply that input. [rules_go #4772][sdk-tools] would let gVisor
    declare the execution-platform `objdump` that Checkescape must invoke.
    Other analyzers need additional declared inputs:
    [#4822][asm-inputs] supplies non-Go sources for assembly checks, and
    [#4825][sdk-archives] would supply target SDK archives for Checkconst.

*   The aspect supports more specific exclusions than the original NoGo JSON
    configuration, for example for unkeyed literals of common range types.
    [Native suppression directives][rules-go-nogo] let us annotate intentional
    exceptions at the relevant source location. [rules_go #4826][asm-suppressions]
    would add the equivalent for assembly. For dependencies, the aspect's
    [policy](../../nogo.yaml) enables external reporting per analyzer.
    Bzlmod's [NoGo scope][nogo-scope] selects packages for validation across
    the entire suite. Put external repositories covered by the old policy in
    that scope, then use analyzer-specific file filters for dependency
    exceptions. Compare configured validation targets and findings on AMD64
    and ARM64 against the aspect before transferring a check. Compare the
    standard library separately: the aspect analyzes it explicitly, outside
    the ordinary Go target graph.

*   The original rules_go NoGo ran as part of compilation, so changing the
    analyzer or its configuration could force a rebuild. That was a reason to
    use an aspect. [rules_go now runs analysis and validation separately][validation],
    so source-only analyzer changes can reuse compilation outputs.

*   The aspect exposes its checks as tests so they can be selected and run by
    the build system. [Native Bazel validations][validation] surface findings
    during the ordinary build or test invocation. Use those validations as
    the CI gate for migrated analyzers. The generated per-package tests add no
    assertions of their own. They currently select both AMD64 and ARM64, so
    move that selection into the Bazel build matrix before deleting the
    wrappers. Tests of the analyzers themselves remain ordinary tests.

*   This package also gave the public build and Google's internal tooling
    a shared set of analyzers. [rules_go #4821][analyzer-suites] would register
    analyzer suites directly, so the public runner could consume shared
    analyzers without owning a separate registry. The aspect also exports
    findings to Google's internal Tricorder through
    [`nogo_aspect_tricorder`](defs.bzl). It forwards the aspect's filtered
    per-architecture findings as `tricorder`. rules_go reports diagnostics
    through Bazel validations and exposes suggested fixes, so it does not
    feed that output group. Removing an analyzer from the aspect therefore
    removes its findings from that feed. Before the first removal, establish
    with the Tricorder maintainers whether the feed is still consumed. If it
    is, give rules_go a declared machine-readable findings output and forward
    it through the `tricorder` output group. Verify that an intentionally
    triggered finding reaches Tricorder with its analyzer, source position,
    and target architecture. Keep the current registrations
    until either that check passes or the consumer confirms it has retired
    the feed.

To add an aspect test for a remaining check, import `nogo_test` from
`defs.bzl` and add a single dependency on a `go_binary` or `go_library`.

[rules-go-nogo]: https://github.com/bazel-contrib/rules_go/blob/37342a6aa/go/nogo.rst
[nogo-scope]: https://github.com/bazel-contrib/rules_go/blob/37342a6aa/docs/go/core/bzlmod.md
[validation]: https://github.com/bazel-contrib/rules_go/commit/29d4e5db
[package-archive]: https://github.com/tamird/rules_go/commit/dceef6ff4
[sdk-tools]: https://github.com/bazel-contrib/rules_go/pull/4772
[asm-inputs]: https://github.com/bazel-contrib/rules_go/pull/4822
[asm-suppressions]: https://github.com/bazel-contrib/rules_go/pull/4826
[sdk-archives]: https://github.com/bazel-contrib/rules_go/pull/4825
[analyzer-suites]: https://github.com/bazel-contrib/rules_go/pull/4821
