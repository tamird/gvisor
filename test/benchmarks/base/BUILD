load("@rules_shell//shell:sh_test.bzl", "sh_test")
load("//test/benchmarks:defs.bzl", "benchmark_test")
load("//tools:defs.bzl", "go_library")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

[
    sh_test(
        name = "syscall_group_" + mode + "_test",
        timeout = "eternal",
        srcs = ["//tools/benchmark/paired:test.sh"],
        args = [
            "--syscall",
            "$(rootpath //test/benchmarks/harness:syscall_comparison_host_docker)",
            "$(rootpath //tools/benchmark/paired:syscall_group.py)",
            "$(rootpath //tools/benchmark/paired:products.json)",
            "$(rootpath //tools/benchmark/paired)",
            "$(rootpath //tools/benchmark/paired:products.json)",
            "$(rootpath @org_golang_x_perf//cmd/benchstat:benchstat)",
            "$(rootpath :syscallbench_test)",
            mode,
        ],
        data = [
            ":syscallbench_test",
            "//test/benchmarks/harness:syscall_comparison_host_docker",
            "//tools/benchmark/paired",
            "//tools/benchmark/paired:products.json",
            "//tools/benchmark/paired:syscall_group.py",
            "@org_golang_x_perf//cmd/benchstat",
        ],
        local = True,
        tags = ["manual"],
        target_compatible_with = ["@platforms//cpu:x86_64"],
    )
    for mode in [
        "preflight",
        "matched",
    ]
]

go_library(
    name = "base",
    testonly = 1,
    srcs = [
        "base.go",
    ],
    deps = [
        "//pkg/test/dockerutil",
        "//test/benchmarks/harness",
    ],
)

benchmark_test(
    name = "startup_test",
    srcs = ["startup_test.go"],
    use_for_pgo = False,
    visibility = ["//:sandbox"],
    deps = [
        "//pkg/test/dockerutil",
        "//pkg/test/testutil",
        "//test/benchmarks/base",
        "//test/benchmarks/harness",
        "//test/metricsviz",
    ],
)

benchmark_test(
    name = "size_test",
    srcs = ["size_test.go"],
    use_for_pgo = False,
    visibility = ["//:sandbox"],
    deps = [
        "//pkg/test/dockerutil",
        "//test/benchmarks/base",
        "//test/benchmarks/harness",
        "//test/benchmarks/tools",
        "//test/metricsviz",
    ],
)

benchmark_test(
    name = "sysbench_test",
    srcs = ["sysbench_test.go"],
    use_for_pgo = True,
    visibility = ["//:sandbox"],
    deps = [
        "//pkg/test/dockerutil",
        "//test/benchmarks/harness",
        "//test/benchmarks/tools",
        "//test/metricsviz",
    ],
)

benchmark_test(
    name = "syscallbench_test",
    srcs = ["syscallbench_test.go"],
    use_for_pgo = False,
    visibility = ["//:sandbox"],
    deps = [
        "//pkg/test/dockerutil",
        "//test/benchmarks/harness",
        "//test/benchmarks/tools",
        "//test/metricsviz",
    ],
)

benchmark_test(
    name = "hackbench_test",
    srcs = ["hackbench_test.go"],
    use_for_pgo = False,
    visibility = ["//:sandbox"],
    deps = [
        "//pkg/test/dockerutil",
        "//test/benchmarks/harness",
        "//test/benchmarks/tools",
        "//test/metricsviz",
    ],
)

benchmark_test(
    name = "usage_test",
    srcs = ["usage_test.go"],
    use_for_pgo = False,
    deps = [
        ":base",
        "//pkg/test/dockerutil",
        "//test/benchmarks/harness",
        "//test/benchmarks/tools",
        "//test/metricsviz",
        "@com_github_docker_docker//api/types/container:go_default_library",
    ],
)

benchmark_test(
    name = "bun_spawn_test",
    srcs = ["bun_spawn_test.go"],
    use_for_pgo = False,
    deps = [
        "//pkg/test/dockerutil",
        "//test/benchmarks/harness",
        "//test/metricsviz",
    ],
)

sh_test(
    name = "startup_admission_test",
    srcs = ["startup_admission.sh"],
    args = [
        "$(rootpath //test/benchmarks/harness:syscall_comparison_host_docker)",
        "$(rootpath //tools/benchmark/paired:products.json)",
        "$(rootpath :startup_test)",
        "$(rootpath //tools/benchmark/paired)",
        "$(rootpath @org_golang_x_perf//cmd/benchstat:benchstat)",
    ],
    data = [
        ":startup_test",
        "//test/benchmarks/harness:syscall_comparison_host_docker",
        "//tools/benchmark/paired",
        "//tools/benchmark/paired:products.json",
        "@org_golang_x_perf//cmd/benchstat",
    ],
    local = True,
    tags = ["manual"],
    target_compatible_with = ["@platforms//cpu:x86_64"],
)
