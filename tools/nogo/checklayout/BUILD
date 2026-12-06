load("@io_bazel_rules_go//go:def.bzl", "go_library")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

go_library(
    name = "checklayout",
    srcs = ["checklayout.go"],
    importpath = "gvisor.dev/gvisor/tools/nogo/checklayout",
    visibility = ["//tools/nogo:__subpackages__"],
    deps = [
        "@org_golang_x_tools//go/analysis",
        "@org_golang_x_tools//go/analysis/passes/fieldalignment",
    ],
)
