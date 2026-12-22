load("//tools:defs.bzl", "go_library", "go_test", "go_test_run")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

# gazelle:exclude sandbox_bench_test.go

go_library(
    name = "sandbox",
    srcs = [
        "debug.go",
        "oci.go",
        "sandbox.go",
        "storage.go",
    ],
    importpath = "gvisor.dev/gvisor/sandboxexec/sandbox",
    visibility = ["//:__subpackages__"],
    deps = [
        "//pkg/abi/linux",
        "//pkg/log",
        "//pkg/sighandling",
        "//runsc/specutils",
        "@com_github_opencontainers_runtime_spec//specs-go:go_default_library",
    ],
)

go_test(
    name = "sandbox_test",
    srcs = [
        "oci_test.go",
        "sandbox_test.go",
        "storage_test.go",
    ],
    data = [
        "//:release",
        "//test/busybox:bin",
    ],
    # As an unprivileged user, sandboxexec runs rootless runsc, which creates
    # user namespaces.
    namespaces = True,
    tags = ["nogotsan"],
    deps = [
        ":sandbox",
        "//pkg/test/testutil",
        "@com_github_opencontainers_runtime_spec//specs-go:go_default_library",
    ],
)

go_test_run(
    name = "sandbox_root_test",
    # As root, sandboxexec builds the root spec and ID mappings, and runs runsc
    # with cgroups, so run sandbox_test as root too.
    privileged = True,
    tags = ["nogotsan"],
    test = ":sandbox_test",
)

# Benchmarks for the sandboxexec Go bindings.
go_test(
    name = "sandbox_benchmark_test",
    size = "large",
    srcs = ["sandbox_bench_test.go"],
    args = [
        "-test.bench=.",
        "-test.run=^$$",
        "-test.benchtime=30x",  # A fixed iteration count.
        "-test.v",
    ],
    data = [
        "//:release",
        "//test/busybox:bin",
    ],
    # As an unprivileged user, sandboxexec runs rootless runsc, which creates
    # user namespaces.
    namespaces = True,
    tags = [
        "manual",
        "nogotsan",
        "notap",
    ],
    deps = [
        ":sandbox",
        "//pkg/test/testutil",
    ],
)
