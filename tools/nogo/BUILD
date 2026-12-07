load("@io_bazel_rules_go//go:def.bzl", "nogo")
load("//tools:defs.bzl", "bzl_library", "go_binary", "go_reset_target", "select_goarch", "select_goos")
load("//tools/nogo:defs.bzl", "nogo_stdlib", "nogo_target")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

nogo_target(
    name = "target",
    goarch = select_goarch(),
    goos = select_goos(),
    visibility = ["//visibility:public"],
)

nogo_stdlib(
    name = "stdlib",
    visibility = ["//visibility:public"],
)

go_binary(
    name = "nogo",
    srcs = ["main.go"],
    pure = True,
    visibility = ["//visibility:public"],
    deps = ["//tools/nogo/cli"],
)

# The exec transition selects the tool platform but preserves Go build modes.
# Reset those modes so that analyzed targets do not configure the analyzer.
go_reset_target(
    name = "nogo_tool",
    dep = ":nogo",
    visibility = ["//visibility:public"],
)

bzl_library(
    name = "defs_bzl",
    srcs = ["defs.bzl"],
    visibility = ["//visibility:private"],
)

nogo(
    name = "source_analyzers",
    analyzer_suites = {
        "//tools/nogo/modernizers": "Analyzers",
        "@org_golang_x_tools//go/analysis/passes/modernize": "Suite",
    },
    check_unused_nolint = True,
    config = "config.json",
    go_mod = "//:go.mod",
    visibility = ["//visibility:public"],
    deps = [
        "//tools/checkaligned",
        "//tools/checkconst",
        "//tools/checkimports",
        "//tools/nogo/checklayout",
        "@org_golang_x_tools//go/analysis/passes/appends",
        "@org_golang_x_tools//go/analysis/passes/asmdecl",
        "@org_golang_x_tools//go/analysis/passes/atomicalign",
        "@org_golang_x_tools//go/analysis/passes/composite",
        "@org_golang_x_tools//go/analysis/passes/copylock",
        "@org_golang_x_tools//go/analysis/passes/deepequalerrors",
        "@org_golang_x_tools//go/analysis/passes/defers",
        "@org_golang_x_tools//go/analysis/passes/framepointer",
        "@org_golang_x_tools//go/analysis/passes/gofix",
        "@org_golang_x_tools//go/analysis/passes/hostport",
        "@org_golang_x_tools//go/analysis/passes/ifaceassert",
        "@org_golang_x_tools//go/analysis/passes/inline",
        "@org_golang_x_tools//go/analysis/passes/lostcancel",
        "@org_golang_x_tools//go/analysis/passes/nilness",
        "@org_golang_x_tools//go/analysis/passes/reflectvaluecompare",
        "@org_golang_x_tools//go/analysis/passes/scannererr",
        "@org_golang_x_tools//go/analysis/passes/sigchanyzer",
        "@org_golang_x_tools//go/analysis/passes/slog",
        "@org_golang_x_tools//go/analysis/passes/sortslice",
        "@org_golang_x_tools//go/analysis/passes/sqlrowserr",
        "@org_golang_x_tools//go/analysis/passes/stdmethods",
        "@org_golang_x_tools//go/analysis/passes/stdversion",
        "@org_golang_x_tools//go/analysis/passes/structtag",
        "@org_golang_x_tools//go/analysis/passes/testinggoroutine",
        "@org_golang_x_tools//go/analysis/passes/timeformat",
        "@org_golang_x_tools//go/analysis/passes/unsafeptr",
        "@org_golang_x_tools//go/analysis/passes/unusedwrite",
        "@org_golang_x_tools//go/analysis/passes/waitgroup",
    ],
)
