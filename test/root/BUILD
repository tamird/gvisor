load("@rules_shell//shell:sh_test.bzl", "sh_test")
load("//tools:defs.bzl", "go_library", "go_test", "requires_cap_sys_admin")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

sh_test(
    name = "owned_daemon_preflight",
    srcs = ["owned_daemon_preflight.sh"],
    args = [
        "$(rootpath //images/basic:alpine_archive)",
        "$(rootpath //images/basic:ubuntu_archive)",
    ],
    data = [
        "//:release",
        "//images/basic:alpine_archive",
        "//images/basic:ubuntu_archive",
    ],
    exec_properties = requires_cap_sys_admin() | {
        "test.container-image": "",
        "test.network": "off",
    },
    tags = ["manual"],
)

go_library(
    name = "root",
    testonly = True,
    srcs = [
        "containerd_harness.go",
        "root.go",
    ],
    deps = [
        "//pkg/test/dockerutil",
        "//pkg/test/testutil",
        "//runsc/flag",
        "@com_github_docker_docker//api/types/mount:go_default_library",
    ],
)

go_test(
    name = "root_test",
    size = "small",
    srcs = [
        "cgroup_test.go",
        "chroot_test.go",
        "main_test.go",
        "oom_score_adj_test.go",
        "runsc_test.go",
        "sandboxposture_test.go",
    ],
    data = [
        "//:release",
    ],
    embed = [":root"],
    local = True,
    pure = True,
    tags = [
        "manual",
    ],
    visibility = ["//:sandbox"],
    deps = [
        "//pkg/cleanup",
        "//pkg/oomscore",
        "//pkg/test/dockerutil",
        "//pkg/test/sandboxposture",
        "//pkg/test/testutil",
        "//runsc/boot/sentryapi",
        "//runsc/cgroup",
        "//runsc/config",
        "//runsc/container",
        "//runsc/flag",
        "//runsc/sandbox",
        "//runsc/specutils",
        "@com_github_cenkalti_backoff//:go_default_library",
        "@com_github_cilium_ebpf//:go_default_library",
        "@com_github_cilium_ebpf//asm:go_default_library",
        "@com_github_cilium_ebpf//link:go_default_library",
        "@com_github_docker_docker//api/types/container:go_default_library",
        "@com_github_docker_docker//api/types/mount:go_default_library",
        "@com_github_moby_sys_capability//:go_default_library",
        "@com_github_opencontainers_runtime_spec//specs-go:go_default_library",
        "@org_golang_x_sys//unix:go_default_library",
    ],
)

go_test(
    name = "crictl_test",
    size = "large",
    srcs = [
        "crictl_emptydir_test.go",
        "crictl_main_test.go",
        "crictl_sandbox_test.go",
        "crictl_test.go",
    ],
    data = [
        "//:release",
    ],
    embed = [":root"],
    local = True,
    pure = True,
    tags = [
        "manual",
    ],
    visibility = ["//:sandbox"],
    deps = [
        "//pkg/cleanup",
        "//pkg/test/criutil",
        "//pkg/test/dockerutil",
        "//pkg/test/sandboxposture",
        "//pkg/test/testutil",
        "//runsc/config",
        "//runsc/flag",
        "//runsc/specutils",
        "@com_github_moby_sys_capability//:go_default_library",
        "@org_golang_x_sys//unix:go_default_library",
    ],
)

go_test(
    name = "runsc_do_test",
    srcs = ["runsc_do_test.go"],
    data = ["//:release"],
    exec_properties = requires_cap_sys_admin(),
    pure = True,
    # This test needs a privileged worker or an explicit sudo invocation.
    tags = [
        "manual",
        "no-sandbox",
    ],
    deps = ["//pkg/test/testutil"],
)

go_test(
    name = "runsc_do_race_test",
    srcs = ["runsc_do_test.go"],
    args = ["-release-dir=release-race"],
    data = ["//:release-race"],
    env = {"GORACE": "halt_on_error=1"},
    exec_properties = requires_cap_sys_admin(),
    nogo = False,  # The ordinary smoke test analyzes the same sources.
    pure = True,
    tags = [
        "manual",
        "no-sandbox",
    ],
    deps = ["//pkg/test/testutil"],
)

go_test(
    name = "portforward_test",
    srcs = ["portforward_test.go"],
    local = True,
    pure = True,
    tags = [
        "manual",
    ],
    visibility = ["//:sandbox"],
    deps = [
        "//pkg/cleanup",
        "//pkg/test/dockerutil",
        "//pkg/test/testutil",
        "//runsc/config",
        "//runsc/flag",
        "//runsc/specutils",
        "@com_github_moby_sys_capability//:go_default_library",
        "@org_golang_x_sync//errgroup:go_default_library",
    ],
)
