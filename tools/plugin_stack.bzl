"""Rules that configure the TLDK network plugin."""

load("//tools:deps.bzl", "deps_test")

def _tldk_config(_settings, _attr):
    return {
        "//external/tools/plugin-stack:tldk": True,
        "@io_bazel_rules_go//go/config:pure": False,
    }

def _tldk_deps_test_impl(ctx):
    return ctx.super()

tldk_deps_test = rule(
    parent = deps_test,
    implementation = _tldk_deps_test_impl,
    cfg = transition(
        implementation = _tldk_config,
        inputs = [],
        outputs = [
            "//external/tools/plugin-stack:tldk",
            "@io_bazel_rules_go//go/config:pure",
        ],
    ),
)
