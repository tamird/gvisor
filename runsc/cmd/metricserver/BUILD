load("//tools:defs.bzl", "go_binary")
load("//tools:release_version.bzl", "RELEASE_VERSION_TOOLCHAINS", "RELEASE_VERSION_X_DEFS")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

filegroup(
    name = "go_export_sources",
    srcs = glob(
        ["*.go"],
        exclude = ["*_test.go"],
    ),
    visibility = ["//:__pkg__"],
)

go_binary(
    name = "runsc-metric-server",
    srcs = [
        "metricserver_main.go",
    ],
    noasan = True,
    pure = True,
    toolchains = RELEASE_VERSION_TOOLCHAINS,
    visibility = [
        "//:sandbox",
    ],
    x_defs = RELEASE_VERSION_X_DEFS,
    deps = [
        "//pkg/log",
        "//runsc/cmd/metricserver/metricservercmd",
        "//runsc/cmd/util",
        "//runsc/config",
        "//runsc/flag",
        "//runsc/gvisorbinaries",
        "//runsc/metricserver",
        "@com_github_google_subcommands//:go_default_library",
    ],
)
