load("//tools:defs.bzl", "go_binary", "go_test")

package(default_applicable_licenses = ["//:license"])

DEPS = [
    "@org_golang_x_perf//benchfmt:go_default_library",
    "@org_golang_x_perf//benchmath:go_default_library",
] + select({
    "@platforms//os:linux": ["@org_golang_x_sys//unix:go_default_library"],
    "//conditions:default": [],
})

SRCS = [
    "affinity_linux.go",
    "affinity_other.go",
    "main.go",
]

go_binary(
    name = "paired",
    srcs = SRCS,
    visibility = ["//visibility:public"],
    deps = DEPS,
)

go_test(
    name = "paired_test",
    srcs = SRCS + ["main_test.go"],
    deps = DEPS,
)
