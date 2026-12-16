load("@rules_shell//shell:sh_test.bzl", "sh_test")
load("//tools:defs.bzl", "go_library", "go_test")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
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

sh_test(
    name = "root_test_rbe",
    size = "large",
    srcs = ["root_test_rbe.sh"],
    args = [
        "$(rootpath :root_test)",
        "$(rootpath //images/basic:alpine_archive)",
        "$(rootpath //images/basic:ubuntu_archive)",
    ],
    data = [
        ":root_test",
        "//:release",
        "//images/basic:alpine_archive",
        "//images/basic:ubuntu_archive",
    ],
    exec_properties = {
        "test.container-image": "docker://gcr.io/flame-public/rbe-ubuntu20-04@sha256:09261f2019e9baa7482f7742cdee8e9972a3971b08af27363a61816b2968f622",
        "test.dockerUser": "root",
        "test.init-dockerd": "false",
        "test.network": "off",
        "test.recycle-runner": "false",
        "test.workload-isolation-type": "firecracker",
    },
    tags = [
        "manual",
        "no-local",
    ],
    target_compatible_with = [
        "@platforms//cpu:x86_64",
        "@platforms//os:linux",
    ],
)
