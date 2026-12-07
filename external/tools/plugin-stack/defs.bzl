"""Build configuration for the TLDK plugin binary."""

load("@with_cfg.bzl//:with_cfg.bzl", "with_cfg")

def _tldk(configured):
    return configured.set(
        Label("//external/tools/plugin-stack:tldk"),
        True,
    ).set(
        Label("@io_bazel_rules_go//go/config:pure"),
        False,
    )

plugin_runtime_binary, _plugin_runtime_transition = _tldk(with_cfg(native.filegroup)).build()

plugin_build, _plugin_build_transition = _tldk(with_cfg(native.filegroup)).set(
    "compilation_mode",
    "opt",
).set(
    "strip",
    "sometimes",
).build()
