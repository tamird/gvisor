"""Rules for static binaries using the LLVM toolchain's musl sysroot."""

load("@rules_cc//cc:defs.bzl", _cc_binary = "cc_binary")
load("@with_cfg.bzl//:with_cfg.bzl", "with_cfg")
load("//tools/bazeldefs:defs.bzl", "select_arch")

# LLVM's GNU sysroot contains dynamic linking stubs, not static libc archives.
# Compile and link static targets and their dependencies against the same
# musl sysroot.
_MUSL_PLATFORMS = select_arch(
    amd64 = [Label("@llvm//platforms:linux_x86_64_musl")],
    arm64 = [Label("@llvm//platforms:linux_aarch64_musl")],
)

musl_cc_binary, _cc_binary_transition = with_cfg(_cc_binary, executable = True).set("platforms", _MUSL_PLATFORMS).build()
