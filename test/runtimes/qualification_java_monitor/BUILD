load("@rules_shell//shell:sh_test.bzl", "sh_test")

sh_test(
    name = "monitor",
    size = "enormous",
    srcs = ["qualify.py"],
    data = ["//images:runtimes/java21/monitor-attach-cause.patch"],
    tags = [
        "local",
        "manual",
    ],
)
