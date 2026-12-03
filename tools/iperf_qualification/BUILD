load("@rules_shell//shell:sh_binary.bzl", "sh_binary")
sh_binary(
    name = "iperf_aa",
    srcs = ["run.sh"],
    testonly = True,
    args = ["$(rootpath //debian:gvisor-release-tar-bz2)", "$(rootpath //test/benchmarks/network:iperf_test)", "$(rootpath :docker_runtime_ready.py)"],
    data = ["//debian:gvisor-release-tar-bz2", "//test/benchmarks/network:iperf_test", ":docker_runtime_ready.py"],
)
