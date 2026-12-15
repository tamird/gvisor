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
    name = "checkpointgofer_binary",
    srcs = ["main.go"],
    pure = True,
    toolchains = RELEASE_VERSION_TOOLCHAINS,
    visibility = [
        "//visibility:public",
    ],
    x_defs = RELEASE_VERSION_X_DEFS,
    deps = [
        "//pkg/sentry/state/stateipc",
        "//pkg/unet",
        "//pkg/urpc",
        "//runsc/checkpointgofer/gcs",
        "//runsc/cli",
        "//runsc/cmd/util",
        "//runsc/flag",
        "//runsc/gvisorbinaries",
        "@com_github_google_subcommands//:go_default_library",
        "@org_golang_x_oauth2//:go_default_library",
    ],
)
