load("@bazel_skylib//lib:shell.bzl", "shell")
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

[
    sh_test(
        name = name,
        timeout = "eternal",
        srcs = ["//tools/benchmark/paired:test.sh"],
        args = [
            "--memory",
            "$(rootpath //test/benchmarks/harness:memory_comparison_host_docker)",
            "$(rootpath //tools/benchmark/paired)",
            "$(rootpath //tools/benchmark/paired:products.json)",
            "-benchstat=$(rootpath @org_golang_x_perf//cmd/benchstat:benchstat)",
            shell.quote("-cases=" + json.encode({
                "//test/benchmarks/base:" + name: [
                    "Sysbench/testname." + group,
                    "Sysbench/testname." + group + "/threads.16",
                ],
            })),
            "-visit-timeout=8m",
            "-iterations=" + str(iterations),
            "-metric-units=sec/op," + metric,
            "-alpha=0.00008333333333333333",
            "-confidence=0.95",
        ] + extra + [
            shell.quote("-" + arm + "=" + json.encode([
                "$(rootpath :sysbench_test)",
                "-test.run=^$$",
                "-test.bench=^BenchmarkSysbench$$/^testname[.]" + group + "$$",
                "-test.benchtime=" + str(iterations) + "x",
                "-test.count=1",
                "-test.v",
                "--config_path=/etc/docker/daemon.json",
                "--pgo-benchmarks=false",
                "--runtime=benchmark-" + runtime,
            ]))
            for arm, runtime in [
                ("a", "baseline"),
                ("b", "candidate"),
            ]
        ],
        data = [
            ":sysbench_test",
            "//test/benchmarks/harness:memory_comparison_host_docker",
            "//tools/benchmark/paired",
            "//tools/benchmark/paired:products.json",
            "@org_golang_x_perf//cmd/benchstat",
        ],
        local = True,
        tags = ["manual"],
        target_compatible_with = ["@platforms//cpu:x86_64"],
    )
    for name, group, iterations, metric, extra in [
        (
            "cpu_paired_preflight_test",
            "CPU",
            1,
            "cpu_events.events_per_second",
            ["-preflight"],
        ),
        ("cpu_paired_test", "CPU", 1000, "cpu_events.events_per_second", []),
        ("memory_paired_test", "Memory", 4, "memory_operations.ops_per_second", []),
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
