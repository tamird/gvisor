"""Test frontends for legacy cgroups on remote workers."""

load("@rules_python//python:py_test.bzl", _py_test = "py_test")
load("@with_cfg.bzl//:with_cfg.bzl", "frontend_test", "with_cfg")
load("//tools/bazeldefs:defs.bzl", "requires_cap_sys_admin")

# The v1 companion owns run_under to install the legacy mount fixture.
def _cgroup_v1_settings(settings, _attr):
    return {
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

# The fixture binds VM-wide controllers and requires a fresh worker.
_CGROUP_V1_TEST_PROPERTIES = requires_cap_sys_admin(ipv6 = True) | {
    "test.EstimatedCPU": "4",
    "test.EstimatedFreeDiskBytes": "20GB",
    "test.EstimatedMemory": "4GB",
    "test.container-image": "docker://gcr.io/flame-public/rbe-ubuntu22-04@sha256:0d84a80bb0fc36ba5381942adcf6493249594dcc9044845c617b78c9b621cae3",
    "test.network": "off",
    "test.recycle-runner": "false",
}

def cgroup_v1_variant(test_rule, name, kwargs):
    """Declares the AMD64 remote variant of a test."""
    tags = kwargs.get("tags", [])
    if any([tag in tags for tag in ["requires-kvm", "local", "manual", "network_plugins", "nogo"]]):
        return
    test_rule(
        name = name + "_cgroup_v1",
        **(kwargs | {
            "exec_properties": kwargs.get("exec_properties", {}) | _CGROUP_V1_TEST_PROPERTIES,
            "tags": tags + ["no-local"],
            "target_compatible_with": kwargs.get("target_compatible_with", []) + select({
                Label("//tools/bazeldefs:rbe_mixed_cgroup_tests"): [],
                "//conditions:default": ["@platforms//:incompatible"],
            }),
        }),
    )

_cgroup_v1_py_test, cgroup_v1_py_test_alias = with_cgroup_v1(_py_test).build()

def py_test(name, **kwargs):
    """Declares a Python test and its cgroup v1 variant."""
    _py_test(name = name, **kwargs)
    cgroup_v1_variant(_cgroup_v1_py_test, name, {"main": name + ".py"} | kwargs)
