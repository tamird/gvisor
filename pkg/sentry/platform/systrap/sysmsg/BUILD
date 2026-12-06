load("@bazel_lib//lib:run_binary.bzl", "run_binary")
load("//tools:arch.bzl", "arch_genrule", "select_arch")
load("//tools:defs.bzl", "freestanding_cc_binary", "go_library")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

# The stub runs inside a sandboxed process. It has no C runtime and must
# contain only position-independent code and data in the layout in pie.lds.S.
freestanding_cc_binary(
    name = "sighandler_object",
    srcs = [
        "atomic.h",
        "sysmsg.h",
        "sysmsg_lib.c",
        "sysmsg_offsets.h",
    ] + select_arch(
        amd64 = [
            "sighandler_amd64.c",
            "sigrestorer_amd64.S",
            "syshandler_amd64.S",
            "sysmsg_offsets_amd64.h",
        ],
        arm64 = [
            "sighandler_arm64.c",
            "sigrestorer_arm64.S",
            "syshandler_arm64.S",
        ],
    ),
    out = "sighandler.built-in.bin.o",
    additional_linker_inputs = ["pie.lds.S"],
    copts = [
        "-Wall",
        "-Werror",
        "-Wno-unused-command-line-argument",
        "-fpie",
        "-fno-builtin",
        "-ffreestanding",
        "-mgeneral-regs-only",
        # pie.lds.S folds .debug* into the .crblob bytes Go embeds. Keep
        # DWARF's build paths out of the mapped stub.
        "-g0",
        "-Wa,--noexecstack",
        "-fno-asynchronous-unwind-tables",
        "-fno-sanitize=all",
        "-fno-stack-protector",
    ] + select_arch(
        amd64 = ["-O2"],
        arm64 = [
            "-O1",
            "-mno-outline-atomics",
        ],
    ),
    features = [
        "-coverage",
        "-default_link_flags",
        "-pie",
    ],
    # The stub uses libc's signal and ucontext types for the kernel signal frame.
    libc_headers = True,
    link_extra_lib = None,
    linkopts = [
        "-nostdlib",
        "-pie",
        "-Wl,--build-id=none",
        # gen_stub needs __export_ symbols even if the stub does not reference them.
        "-Wl,--no-gc-sections",
        "-Wl,-z,noexecstack",
        "-Wl,-T,$(execpath pie.lds.S)",
    ],
    local_defines = select_arch(
        amd64 = ["PAGE_SIZE=4096"],
        arm64 = [],
    ),
)

run_binary(
    name = "sighandler_data",
    srcs = [":sighandler_object"],
    outs = [
        "sighandler.built-in.bin",
        "sighandler.go.arch",
    ],
    args = [
        "$(location :sighandler_object)",
        "$(RULEDIR)/sighandler.built-in.bin",
        "$(RULEDIR)/sighandler.go.arch",
    ],
    tool = "//tools/systrap_offsets:gen_stub",
)

arch_genrule(
    name = "sighandler_binary_arch",
    src = ":sighandler.built-in.bin",
    template = "sighandler.built-in.%s.bin",
)

arch_genrule(
    name = "sighandler_go_arch",
    src = ":sighandler.go.arch",
    template = "sighandler_%s.go",
)

go_library(
    name = "sysmsg",
    srcs = [
        "sysmsg.go",
        "sysmsg_amd64.go",
        "sysmsg_arm64.go",
        "sysmsg_layout_amd64.go",
        "sysmsg_layout_arm64.go",
        "sysmsg_unsafe.go",
        ":sighandler_go_arch",
    ],
    embedsrcs = [
        ":sighandler_binary_arch",  # keep
    ],
    visibility = ["//:sandbox"],
    deps = [
        "//pkg/abi/linux",
        "//pkg/cpuid",
        "//pkg/hostarch",
        "//pkg/hostsyscall",
        "//pkg/sentry/platform",
        "@org_golang_x_sys//unix:go_default_library",
    ],
)
