load("@io_bazel_rules_go//go:def.bzl", "go_sdk_tool")
load("//tools:defs.bzl", "go_library", "go_test")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

go_sdk_tool(
    name = "objdump",
    tool = "objdump",
)

go_library(
    name = "checkescape",
    srcs = ["checkescape.go"],
    data = [":objdump"],
    importpath = "gvisor.dev/gvisor/tools/checkescape",
    nogo = False,
    visibility = ["//tools/nogo:__subpackages__"],
    deps = [
        "//tools/nogo/flags",
        "@io_bazel_rules_go//go/runfiles",
        "@org_golang_x_tools//go/analysis:go_default_library",
        "@org_golang_x_tools//go/analysis/passes/buildssa:go_default_library",
        "@org_golang_x_tools//go/ssa:go_default_library",
    ],
)

go_test(
    name = "checkescape_test",
    srcs = ["checkescape_test.go"],
    embed = [":checkescape"],
    deps = ["@org_golang_x_tools//go/analysis:go_default_library"],
)
