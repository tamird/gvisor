load("//tools:defs.bzl", "go_test", "requires_cap_sys_admin")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

go_test(
    name = "fsstress_test",
    size = "large",
    args = ["-image=$(rootpath //images/basic:fsstress_test_archive)"],
    srcs = [
        "fsstress_test.go",
    ],
    data = [
        "//:release",
        "//images/basic:fsstress_test_archive",
    ],
    exec_properties = requires_cap_sys_admin(),
    tags = ["no-sandbox"],
    deps = [
        "//pkg/test/testutil",
        "//sandboxexec/sandbox",
        "@com_github_containerd_containerd_v2//pkg/archive:go_default_library",
        "@com_github_containerd_containerd_v2//pkg/archive/compression:go_default_library",
    ],
)
