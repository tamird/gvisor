"""Test frontends for native ARM64 and legacy cgroup workers."""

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

def _test_variant(test_rule, name, suffix, enabled, kwargs, test_properties = {}):
    tags = kwargs.get("tags", [])
    if any([tag in tags for tag in ["requires-kvm", "local", "manual", "network_plugins", "nogo"]]):
        return
    test_rule(
        name = name + suffix,
        **(kwargs | {
            "exec_properties": kwargs.get("exec_properties", {}) | test_properties,
            "tags": tags + ["no-local"],
            "target_compatible_with": kwargs.get("target_compatible_with", []) + select({
                enabled: [],
                "//conditions:default": ["@platforms//:incompatible"],
            }),
        }),
    )

def cgroup_v1_variant(test_rule, name, kwargs):
    """Declares the AMD64 legacy cgroup variant of a test."""
    _test_variant(
        test_rule,
        name,
        "_cgroup_v1",
        Label("//tools/bazeldefs:rbe_mixed_cgroup_tests"),
        kwargs,
        test_properties = _CGROUP_V1_TEST_PROPERTIES,
    )

def _arm64_settings(_settings, _attr):
    return {
        "//command_line_option:cpu": "aarch64",
        "//command_line_option:platforms": [Label("//tools/bazeldefs:linux_arm64")],
    }

arm64_transition = transition(
    implementation = _arm64_settings,
    inputs = [],
    outputs = [
        "//command_line_option:cpu",
        "//command_line_option:platforms",
    ],
)

_arm64_frontend_test = rule(
    implementation = lambda ctx: ctx.super(),
    parent = frontend_test,
    cfg = arm64_transition,
)

def with_arm64(test_rule):
    """Selects ARM64 for the test binary and its TestRunner action."""
    return with_cfg(test_rule, test_frontend = _arm64_frontend_test)

def arm64_variant(test_rule, name, kwargs):
    """Declares the ARM64 variant of a test."""
    _test_variant(
        test_rule,
        name,
        "_arm64",
        Label("//tools/bazeldefs:rbe_arm64_test_variants"),
        kwargs,
    )

_cgroup_v1_py_test, cgroup_v1_py_test_alias = with_cgroup_v1(_py_test).build()

_arm64_py_test, arm64_py_test_alias = with_arm64(_py_test).build()

def py_test(name, **kwargs):
    """Declares a Python test and its remote variants."""
    _py_test(name = name, **kwargs)
    kwargs = {"main": name + ".py"} | kwargs
    cgroup_v1_variant(_cgroup_v1_py_test, name, kwargs)
    arm64_variant(_arm64_py_test, name, kwargs)
