"""Provides the executor pools selected by the device worker deployment."""

def _pool(ctx, device):
    prefix = "gvisor-" + device + "-"
    name = ctx.getenv("GVISOR_RBE_" + device.upper() + "_POOL")
    if not name:
        return prefix + "unconfigured"
    suffix = name[len(prefix):]
    if not name.startswith(prefix) or len(suffix) != 24 or any([
        digit not in "0123456789abcdef"
        for digit in suffix.elems()
    ]):
        fail("Expected the %s pool from the device_pools Terraform output, got %r" % (device, name))
    return name

def _device_pools_impl(ctx):
    ctx.file("BUILD.bazel", "")
    ctx.file("pools.bzl", "KVM_POOL = %r\nGPU_POOL = %r\n" % (
        _pool(ctx, "kvm"),
        _pool(ctx, "gpu"),
    ))

device_pools = repository_rule(implementation = _device_pools_impl)
