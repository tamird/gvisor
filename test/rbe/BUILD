load("//tools:defs.bzl", "go_test")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

go_test(
    name = "kvm_boot_test",
    size = "small",
    srcs = ["kvm_test.go"],
    data = ["//:release"],
    exec_properties = {
        "test.Pool": "gvisor-kvm",
        "test.dockerUser": "root",
        "test.network": "off",
        "test.use-self-hosted-executors": "true",
        "test.workload-isolation-type": "oci",
    },
    tags = ["manual"],
    deps = ["//pkg/test/testutil"],
)

go_test(
    name = "cuda_vector_add_test",
    size = "small",
    srcs = ["cuda_test.go"],
    data = ["//:release"],
    exec_properties = {
        "test.Pool": "gvisor-gpu",
        "test.dockerUser": "root",
        "test.network": "off",
        "test.use-self-hosted-executors": "true",
        "test.workload-isolation-type": "oci",
    },
    tags = ["manual"],
    target_compatible_with = [
        "@platforms//cpu:x86_64",
        "@platforms//os:linux",
    ],
    deps = [
        "//pkg/test/testutil",
        "@com_github_opencontainers_runtime_spec//specs-go:go_default_library",
        "@org_golang_x_sys//unix:go_default_library",
    ],
)
