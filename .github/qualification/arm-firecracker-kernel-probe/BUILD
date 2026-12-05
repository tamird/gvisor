load("@rules_shell//shell:sh_test.bzl", "sh_test")

sh_test(
    name = "kernel",
    size = "small",
    srcs = ["kernel.sh"],
    exec_compatible_with = ["@platforms//cpu:aarch64"],
    exec_properties = {
        "Arch": "arm64",
        "network": "off",
        "workload-isolation-type": "firecracker",
    },
)
