load("@bazel_skylib//lib:shell.bzl", "shell")
load("@rules_shell//shell:sh_test.bzl", "sh_test")
load("//test/benchmarks:defs.bzl", "benchmark_test")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

benchmark_test(
    name = "bazel_test",
    srcs = ["bazel_test.go"],
    use_for_pgo = False,
    visibility = ["//:sandbox"],
    deps = [
        "//pkg/cleanup",
        "//pkg/test/dockerutil",
        "//test/benchmarks/fs/fsbench",
        "//test/benchmarks/harness",
        "//test/benchmarks/tools",
        "@com_github_docker_docker//api/types/mount:go_default_library",
    ],
)

benchmark_test(
    name = "fio_test",
    srcs = ["fio_test.go"],
    use_for_pgo = False,
    visibility = ["//:sandbox"],
    deps = [
        "//pkg/cleanup",
        "//pkg/test/dockerutil",
        "//test/benchmarks/harness",
        "//test/benchmarks/tools",
        "//test/metricsviz",
        "@com_github_docker_docker//api/types/mount:go_default_library",
    ],
)

benchmark_test(
    name = "rubydev_test",
    srcs = ["rubydev_test.go"],
    use_for_pgo = True,
    visibility = ["//:sandbox"],
    deps = [
        "//pkg/test/dockerutil",
        "//test/benchmarks/fs/fsbench",
        "//test/benchmarks/harness",
        "//test/benchmarks/tools",
    ],
)

[
    sh_test(
        name = name,
        timeout = "eternal",
        srcs = ["//tools/benchmark/paired:test.sh"],
        args = [
            "--ruby",
            "$(rootpath //test/benchmarks/harness:ruby_comparison_host_docker)",
            "$(rootpath //tools/benchmark/paired)",
            "$(rootpath //tools/benchmark/paired:products.json)",
            "-benchstat=$(rootpath @org_golang_x_perf//cmd/benchstat:benchstat)",
            shell.quote("-cases=" + json.encode({
                "//test/benchmarks/fs:" + name: [
                    "RubyNoOpTest/page_cache." + cache + "/filesystem." + filesystem
                    for cache in [
                        "clean",
                        "dirty",
                    ]
                    for filesystem in [
                        "bindfs",
                        "fusefs",
                        "rootfs",
                        "tmpfs",
                    ]
                ],
            })),
            "-visit-timeout=8m",
            "-iterations=1",
            "-metric-units=sec/op",
            "-alpha=0.00025",
            "-confidence=0.95",
        ] + extra + [
            shell.quote("-" + arm + "=" + json.encode([
                "$(rootpath :rubydev_test)",
                "-test.run=^$$",
                "-test.bench=^BenchmarkRubyNoOpTest$$",
                "-test.benchtime=1x",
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
            ":rubydev_test",
            "//test/benchmarks/harness:ruby_comparison_host_docker",
            "//tools/benchmark/paired",
            "//tools/benchmark/paired:products.json",
            "@org_golang_x_perf//cmd/benchstat",
        ],
        local = True,
        tags = ["manual"],
        target_compatible_with = ["@platforms//cpu:x86_64"],
    )
    for name, extra in [
        (
            "rubynoop_paired_preflight_test",
            ["-preflight"],
        ),
        ("rubynoop_paired_test", []),
    ]
]
