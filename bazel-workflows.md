# gVisor build and test workflows

The Bazel graph owns build inputs, test membership, variants and worker
requirements. A single Bazel invocation must be able to select the complete
supported graph. How often CI selects expensive integration tests is a separate
decision based on measured cache reuse, elapsed time and regression coverage.

| Workflow | Selection | Owner |
| --- | --- | --- |
| Local development | Explicit targets and a small set of named suites for common tasks such as unit tests. | Bazel declares membership. Make may provide a short alias with documented arguments. |
| PR First Pass | Compile, static checks and broadly reusable tests. Add integration coverage where it catches regressions worth the cost. | Bazel owns targets and execution requirements. CI invokes the selection and reports results. |
| Full qualification | All supported build variants, recurring checks and integration suites, including hardware-dependent tests on eligible workers. | Bazel selects and schedules the graph. An explicit invocation or scheduled CI job selects full qualification. |
| Release and local serving | Build declared archives and images. Publish, deploy or load an artifact through an explicit command. | Bazel produces the artifact. The host or CI supplies credentials and performs the side effect. |

Keep a Make alias only when its name corresponds to a documented workflow.
Keep source lists, variant selection, test exclusions, and worker placement in
Bazel. A CI job can set scheduling, credentials and reporting options and
invoke Bazel or a stable Make alias. Historical shards and exclusions need
an identified coverage or operational reason to survive.

Before defining a narrower First Pass integration suite, compare repeated
runs on a fixed head with representative PR edits. Record test action cache
hits separately from compile cache hits, wall time, worker availability, and
tests each selection omits. Check what invalidates the expensive tests, such as
a shared runsc binary or image. Narrow selection only where the evidence
supports it and retain omitted coverage in full qualification.

For the native unit-test proposal, define the unit workflow and check its
coverage first. Removing the builder image is valuable when the same Bazel
entry point works on a developer machine and on CI with declared dependencies.
Any temporary CI wrapper should identify the dependency it removes and the
condition for deleting the wrapper.
