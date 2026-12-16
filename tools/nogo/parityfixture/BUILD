load("//tools:defs.bzl", "go_library")
load("//tools/nogo:defs.bzl", "native_nogo_findings", "nogo_config", "nogo_test")

go_library(
    name = "parityfixture",
    srcs = ["fixture.go"],
    marshal = False,
    nogo = False,
    stateify = False,
    deps = ["//tools/nogo/parityfixture/dep"],
)

nogo_config(
    name = "config",
    srcs = ["config.yaml"],
)

nogo_test(
    name = "legacy_report",
    config = ":config",
    deps = [":parityfixture"],
)

native_nogo_findings(
    name = "native_report",
    config = ":config",
    deps = [":parityfixture"],
)
