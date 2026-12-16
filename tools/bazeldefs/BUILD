load("@bazel_skylib//rules:common_settings.bzl", "bool_flag")
load("//tools:defs.bzl", "bzl_library")

package(
    default_applicable_licenses = ["//:license"],
    default_visibility = ["//:sandbox"],
    licenses = ["notice"],
)

# Shared by ordinary and namespace-dependent remote test actions.
_RBE_EXEC_PROPERTIES = {
    "OSFamily": "linux",
    "container-image": "docker://docker.io/library/ubuntu@sha256:b8b6ee6aa931ecd9d0d952abc34dc0e5f7c6a30c6bb71b079fe399fde0329c02",
    "network": "off",
    "workload-isolation-type": "oci",
}

# These also serve as host platforms. Preserve the Go cgo constraints while
# adding worker routing for compilation and host-configured test actions.
platform(
    name = "rbe_linux_amd64",
    exec_properties = dict(
        _RBE_EXEC_PROPERTIES,
        Arch = "amd64",
    ),
    parents = ["@io_bazel_rules_go//go/toolchain:linux_amd64_cgo"],
)

platform(
    name = "rbe_linux_arm64",
    exec_properties = dict(
        _RBE_EXEC_PROPERTIES,
        Arch = "arm64",
    ),
    parents = ["@io_bazel_rules_go//go/toolchain:linux_arm64_cgo"],
)

config_setting(
    name = "rbe",
    define_values = {"rbe": "true"},
)

# Select extra test coverage independently of test toolchain resolution.
bool_flag(
    name = "mixed_cgroup_tests",
    build_setting_default = False,
)

config_setting(
    name = "rbe_mixed_cgroup_tests",
    constraint_values = [
        "@platforms//cpu:x86_64",
        "@platforms//os:linux",
    ],
    define_values = {"rbe": "true"},
    flag_values = {":mixed_cgroup_tests": "true"},
)

bool_flag(
    name = "arm64_test_variants",
    build_setting_default = False,
)

config_setting(
    name = "rbe_arm64_test_variants",
    define_values = {"rbe": "true"},
    flag_values = {":arm64_test_variants": "true"},
)

bzl_library(
    name = "platforms_bzl",
    srcs = ["platforms.bzl"],
    visibility = ["//:sandbox"],
)

bzl_library(
    name = "tags_bzl",
    srcs = ["tags.bzl"],
    visibility = ["//visibility:private"],
)

bzl_library(
    name = "defs_bzl",
    srcs = ["defs.bzl"],
    visibility = ["//visibility:private"],
    deps = [
        "@bazel_skylib//rules/directory:providers",
        "@rules_cc//cc/common",
    ],
)

bzl_library(
    name = "test_variants_bzl",
    srcs = ["test_variants.bzl"],
    deps = [":defs_bzl"],
)

bzl_library(
    name = "go_bzl",
    srcs = ["go.bzl"],
    visibility = ["//visibility:private"],
    deps = [
        ":defs_bzl",
        ":test_variants_bzl",
    ],
)

# Keep Go's pure/cgo mode in its build settings, not the target platform:
# Bazel 9 also uses target constraints to select a test execution platform.
platform(
    name = "linux_amd64",
    constraint_values = [
        "@platforms//cpu:x86_64",
        "@platforms//os:linux",
    ],
    visibility = ["//visibility:public"],
)

platform(
    name = "linux_arm64",
    constraint_values = [
        "@platforms//cpu:aarch64",
        "@platforms//os:linux",
    ],
    visibility = ["//visibility:public"],
)

config_setting(
    name = "amd64",
    constraint_values = [
        "@platforms//cpu:x86_64",
    ],
)

config_setting(
    name = "arm64",
    constraint_values = [
        "@platforms//cpu:aarch64",
    ],
)

config_setting(
    name = "riscv64",
    constraint_values = [
        "@platforms//cpu:riscv64",
    ],
)

genrule(
    name = "version",
    outs = ["version.txt"],
    cmd = "cat bazel-out/stable-status.txt | grep STABLE_VERSION | cut -d' ' -f2- | sed 's/^[^[:digit:]]*//g' >$@",
    stamp = 1,
    tags = [
        "manual",
        "nobuilder",
        "notap",
    ],
    visibility = ["//:sandbox"],
)
