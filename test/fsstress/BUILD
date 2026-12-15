load("//tools:defs.bzl", "go_library", "go_test", "requires_cap_sys_admin")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

go_test(
    name = "fsstress_test",
    size = "large",
    srcs = [
        "fsstress_test.go",
    ],
    data = [
        "//:release",
        "//images/basic:fsstress_test_archive",
    ],
    embed = [":fsstress"],
    exec_properties = requires_cap_sys_admin(),
    tags = ["no-sandbox"],
    deps = [
        "//pkg/test/testutil",
        "//sandboxexec/sandbox",
        "@com_github_containerd_containerd_v2//pkg/archive:go_default_library",
        "@com_github_containerd_containerd_v2//pkg/archive/compression:go_default_library",
    ],
)

go_library(
    name = "fsstress",
    srcs = ["fsstress.go"],
)
