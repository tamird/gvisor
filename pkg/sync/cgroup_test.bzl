"""Qualification of cgroup variants in one Bazel invocation."""

load("@io_bazel_rules_go//go:def.bzl", "go_test")
load("@with_cfg.bzl//:with_cfg.bzl", "frontend_test", "with_cfg")

def _cgroup_v1_settings(settings, _attr):
    return {
        "//command_line_option:extra_execution_platforms": [
            str(Label("//tools/bazeldefs:rbe_linux_amd64_cgroup_v1")),
        ],
        "//command_line_option:run_under": "//test/rbe:cgroup_v1",
        "//command_line_option:test_env": [
            value
            for value in settings["//command_line_option:test_env"]
            if value.split("=", 1)[0] != "CGROUPV2"
        ] + ["CGROUPV2=false"],
    }

_cgroup_v1_transition = transition(
    implementation = _cgroup_v1_settings,
    inputs = ["//command_line_option:test_env"],
    outputs = [
        "//command_line_option:extra_execution_platforms",
        "//command_line_option:run_under",
        "//command_line_option:test_env",
    ],
)

_cgroup_v1_frontend_test = rule(
    implementation = lambda ctx: ctx.super(),
    parent = frontend_test,
    cfg = _cgroup_v1_transition,
)

cgroup_v1_go_test, _cgroup_v1_go_test_ = with_cfg(
    go_test,
    test_frontend = _cgroup_v1_frontend_test,
).build()
