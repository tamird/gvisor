"""Platforms and remote syscall test requirements."""

# KVM and slimvm need separate worker contracts.
REMOTE_SYSCALL_PLATFORMS = ("native", "ptrace", "systrap")

def syscall_test_exec_properties(platform, overrides):
    """Returns remote syscall test defaults with the target properties applied.

    Args:
      platform: Native or runsc platform used by the test runner.
      overrides: Execution properties declared by the test target.

    Returns:
      Test-runner properties; compilation keeps the execution platform's defaults.
    """
    properties = {}

    if platform in REMOTE_SYSCALL_PLATFORMS:
        # https://www.buildbuddy.io/docs/rbe-microvms/
        # https://www.buildbuddy.io/docs/rbe-platforms/
        properties = {
            "test.dockerUser": "root",
            # Firecracker otherwise boots with ipv6.disable=1.
            "test.network-enable-ipv6": "true",
            "test.workload-isolation-type": "firecracker",
        }
    return select({
        Label("//tools/bazeldefs:rbe"): properties | overrides,
        "//conditions:default": overrides,
    })

# Platform to associated tags.
platforms = {
    "ptrace": [],
    "kvm": [],
    "slimvm": ["manual", "requires-slimvm"],
    "systrap": [],
}

# Capabilities that platforms may or may not support.
# Used by platform_util.cc to determine which syscall tests are appropriate.
_CAPABILITY_32BIT = "32BIT"
_CAPABILITY_ALIGNMENT_CHECK = "ALIGNMENT_CHECK"
_CAPABILITY_MULTIPROCESS = "MULTIPROCESS"
_CAPABILITY_INT3 = "INT3"
_CAPABILITY_VSYSCALL = "VSYSCALL"
_CAPABILITY_POINTER_AUTH = "POINTER_AUTH"

# platform_capabilities maps platform names to a dictionary of capabilities mapped to
# True (supported) or False (unsupported).
platform_capabilities = {
    "ptrace": {
        _CAPABILITY_32BIT: False,
        _CAPABILITY_ALIGNMENT_CHECK: True,
        _CAPABILITY_MULTIPROCESS: True,
        _CAPABILITY_INT3: True,
        _CAPABILITY_VSYSCALL: True,
        _CAPABILITY_POINTER_AUTH: False,
    },
    "systrap": {
        _CAPABILITY_32BIT: False,
        _CAPABILITY_ALIGNMENT_CHECK: True,
        _CAPABILITY_MULTIPROCESS: True,
        _CAPABILITY_INT3: True,
        _CAPABILITY_VSYSCALL: True,
        _CAPABILITY_POINTER_AUTH: True,
    },
    "kvm": {
        _CAPABILITY_32BIT: False,
        _CAPABILITY_ALIGNMENT_CHECK: True,
        _CAPABILITY_MULTIPROCESS: True,
        _CAPABILITY_INT3: False,
        _CAPABILITY_VSYSCALL: True,
        _CAPABILITY_POINTER_AUTH: True,
    },
    "slimvm": {
        _CAPABILITY_32BIT: False,
        _CAPABILITY_ALIGNMENT_CHECK: True,
        _CAPABILITY_MULTIPROCESS: True,
        _CAPABILITY_INT3: False,
        _CAPABILITY_VSYSCALL: True,
        _CAPABILITY_POINTER_AUTH: False,
    },
}

default_platform = "systrap"
save_restore_platforms = ["systrap"]
