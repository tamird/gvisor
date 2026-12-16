"""Test frontends for legacy cgroups on remote workers."""

load("@rules_python//python:py_test.bzl", _py_test = "py_test")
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

def with_cgroup_v1(test_rule):
    """Wraps a test with the cgroup v1 TestRunner configuration."""
    return with_cfg(test_rule, test_frontend = _cgroup_v1_frontend_test)

def cgroup_v1_variant(test_rule, name, kwargs):
    """Declares the AMD64 remote variant of a test."""
    test_rule(
        name = name + "_cgroup_v1",
        **(kwargs | {
            "tags": kwargs.get("tags", []) + ["no-local"],
            "target_compatible_with": kwargs.get("target_compatible_with", []) + [
                "@platforms//cpu:x86_64",
            ] + select({
                Label("//tools/bazeldefs:rbe"): [],
                "//conditions:default": ["@platforms//:incompatible"],
            }),
        }),
    )

_cgroup_v1_py_test, cgroup_v1_py_test_alias = with_cgroup_v1(_py_test).build()

def py_test(name, **kwargs):
    """Declares a Python test and its cgroup v1 variant."""
    _py_test(name = name, **kwargs)
    cgroup_v1_variant(_cgroup_v1_py_test, name, kwargs)
