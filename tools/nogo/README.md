# Running Go static analysis

Build or test a Go target as usual to run the source analyzers registered in
[`source_analyzers`](BUILD). Bazel reports their findings during validation.
For example, run `bazel build //pkg/log`.

Run a package's `_nogo` test to include the checks still hosted by the gVisor
aspect. These tests check AMD64 and ARM64. Run the entire NoGo test suite to
check multiple packages together.

```sh
bazel test //pkg/log:log_nogo
bazel test --keep_going --test_tag_filters=nogo --build_tests_only //...
```

Use a [rules_go NoGo directive][rules-go-nogo] to suppress a native source
diagnostic at the relevant code. Name the analyzer and explain the reason.
For example, the deliberate fault in
[`pkg/sentry/platform/kvm/kvm_test.go`](../../pkg/sentry/platform/kvm/kvm_test.go)
uses `//nolint:nilness`. The checks in [`check/analyzers.go`](check/analyzers.go)
still use [`nogo.yaml`](../../nogo.yaml).

## Checks that still need the gVisor aspect

[rules_go #4821][analyzer-suites] adds native registration for analyzer suites
such as x/tools modernize.

- Assembly checks can read non-Go files through [rules_go #4822][asm-inputs].
  [rules_go #4826][asm-suppressions] adds inline assembly suppressions.
- Checkconst needs access to target SDK archives even when a package does
  not import the relevant runtime package. [rules_go #4825][sdk-archives]
  adds that input.
- Checkescape reads the analyzed package's compiled object code. Keep running
  its `_nogo` tests until rules_go can supply that artifact to the analyzer.
- Dependency checks still use the aspect's per-analyzer policy for external
  packages. rules_go supports selecting external packages through
  [NoGo scope][rules-go-nogo]. The checks can move once the native scope and
  analyzer policies cover the same dependencies.

[rules-go-nogo]: https://github.com/bazel-contrib/rules_go/blob/37342a6aa/go/nogo.rst
[asm-inputs]: https://github.com/bazel-contrib/rules_go/pull/4822
[asm-suppressions]: https://github.com/bazel-contrib/rules_go/pull/4826
[sdk-archives]: https://github.com/bazel-contrib/rules_go/pull/4825
[analyzer-suites]: https://github.com/bazel-contrib/rules_go/pull/4821
