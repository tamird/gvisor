# This package contains a standalone rseq test binary. This binary must not
# depend on libc, which might use rseq itself.

load("//tools:arch.bzl", "select_arch")
load("//tools:defs.bzl", "cc_library", "freestanding_cc_binary")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

freestanding_cc_binary(
    name = "rseq_binary",
    testonly = True,
    srcs = [
        "critical.h",
        "rseq.cc",
        "syscalls.h",
        "test.h",
        "types.h",
        "uapi.h",
    ] + select_arch(
        amd64 = [
            "critical_amd64.S",
            "start_amd64.S",
        ],
        arm64 = [
            "critical_arm64.S",
            "start_arm64.S",
        ],
        no_match_error = "unsupported architecture",
    ),
    out = "rseq",
    copts = [
        "-Wall",
        "-Werror",
        "-O2",
        "-ffreestanding",
        "-fno-exceptions",
        "-fno-stack-protector",
    ],
    # The fixture uses Linux UAPI types but must not link libc.
    libc_headers = True,
    link_extra_lib = None,
    linkopts = [
        "-static",
        "-nostdlib",
    ],
    visibility = ["//:sandbox"],
)

cc_library(
    name = "lib",
    testonly = 1,
    hdrs = [
        "test.h",
        "uapi.h",
    ],
    visibility = ["//:sandbox"],
)
