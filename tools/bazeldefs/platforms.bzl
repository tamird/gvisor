"""Platforms and remote syscall test requirements."""

# Supplies iproute2 and OpenBSD netcat to the rtnetlink test actions.
# https://github.com/istio/istio/blob/1d6649895/docker/Dockerfile.base
_RBE_NETWORK_TOOLS_IMAGE = "docker://docker.io/istio/base@sha256:cab6852ff5ae39349136f41af6ee892a228c8fb9634ec25e7550bd9b517a7a93"

def syscall_test_exec_properties(platform, network_tools = False):
    """Returns defaults for remote syscall test execution.

    Args:
      platform: Native or runsc platform used by the test runner.
      network_tools: Whether the test requires iproute2 and OpenBSD netcat.

    Returns:
      Test-runner properties; compilation keeps the execution platform's defaults.
    """
    properties = {}

    # KVM and slimvm need separate worker contracts.
    if platform in ("native", "ptrace", "systrap"):
        properties = {
            "test.dockerUser": "root",
            # Firecracker otherwise boots with ipv6.disable=1.
            "test.network-enable-ipv6": "true",
            "test.workload-isolation-type": "firecracker",
        }
    if network_tools:
        properties["test.container-image"] = _RBE_NETWORK_TOOLS_IMAGE
    return select({
        Label("//tools/bazeldefs:rbe"): properties,
        "//conditions:default": {},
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
