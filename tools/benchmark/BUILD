load("@rules_shell//shell:sh_binary.bzl", "sh_binary")

package(default_applicable_licenses = ["//:license"])

sh_binary(
    name = "capture_release",
    srcs = ["capture_release.sh"],
    args = ["$(rootpath //debian:gvisor-release-tar-bz2)"],
    data = ["//debian:gvisor-release-tar-bz2"],
)
