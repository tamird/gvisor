"""Static helper for the packet capture integration."""

load("@rules_cc//cc:cc_binary.bzl", "cc_binary")
load("@with_cfg.bzl//:with_cfg.bzl", "with_cfg")

# The wrapper instantiates the generated transition alias.
static_router, _static_router_alias = with_cfg(cc_binary).set(
    "platforms",
    [Label("@llvm//platforms:linux_x86_64_musl")],
).build()
