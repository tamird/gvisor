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
    name = "runsc-netgofer",
    srcs = [
        "main.go",
    ],
    noasan = True,
    pure = True,
    toolchains = RELEASE_VERSION_TOOLCHAINS,
    visibility = [
        "//:sandbox",
    ],
    x_defs = RELEASE_VERSION_X_DEFS,
    deps = [
        "//runsc/cli",
        "//runsc/cmd/util",
        "//runsc/gofer/net",
        "//runsc/gvisorbinaries",
    ],
)
