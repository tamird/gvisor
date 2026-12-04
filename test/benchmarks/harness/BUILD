load("@rules_shell//shell:sh_binary.bzl", "sh_binary")
load("//tools:defs.bzl", "go_library")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

sh_binary(
    name = "syscall_comparison_host_docker",
    srcs = ["host_docker.sh"],
    data = [
        "//:release",
        "//images:benchmark_alpine_load",
        "//images/benchmarks/syscallbench:syscallbench_load",
        "//test/benchmarks/harness/reload_docker",
        "@startup_baseline_release//:baseline-release.tar.bz2",
    ],
    tags = ["manual"],
    target_compatible_with = ["@platforms//cpu:x86_64"],
    visibility = ["//:sandbox"],
)

go_library(
    name = "harness",
    testonly = 1,
    srcs = [
        "harness.go",
        "machine.go",
        "util.go",
    ],
    importpath = "gvisor.dev/gvisor/test/benchmarks/harness",
    visibility = ["//:sandbox"],
    deps = [
        "//pkg/cleanup",
        "//pkg/test/dockerutil",
        "//pkg/test/testutil",
        "@com_github_docker_docker//api/types/mount:go_default_library",
    ],
)

sh_binary(
    name = "memory_comparison_host_docker",
    srcs = ["host_docker.sh"],
    data = [
        "//:release",
        "//images:benchmark_alpine_load",
        "//images:benchmark_sysbench_load",
        "//test/benchmarks/harness/reload_docker",
        "//tools/benchmark/paired",
        "@startup_baseline_release//:baseline-release.tar.bz2",
    ],
    tags = ["manual"],
    target_compatible_with = ["@platforms//cpu:x86_64"],
    visibility = ["//:sandbox"],
)

sh_binary(
    name = "ruby_comparison_host_docker",
    srcs = ["host_docker.sh"],
    data = [
        "//:release",
        "//images:benchmark_alpine_load",
        "//images:benchmark_rubydev_load",
        "//test/benchmarks/harness/reload_docker",
        "//tools/benchmark/paired",
        "@startup_baseline_release//:baseline-release.tar.bz2",
    ],
    tags = ["manual"],
    target_compatible_with = ["@platforms//cpu:x86_64"],
    visibility = ["//:sandbox"],
)
