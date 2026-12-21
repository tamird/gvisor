load("//tools:defs.bzl", "go_binary")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

go_binary(
    name = "licensecheck",
    srcs = ["main.go"],
    data = [
        "@node_runtime_tests//:tools/doc/package-lock.json",
        "@node_runtime_tests//:tools/eslint/package-lock.json",
    ],
    deps = [
        "//tools/licensecheck",
        "@io_bazel_rules_go//go/runfiles",
    ],
)
