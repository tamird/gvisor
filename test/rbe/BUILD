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
