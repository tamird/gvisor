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

genrule(
    name = "vector_add_binary",
    outs = ["vectorAdd"],
    cmd = "/usr/local/cuda/bin/nvcc --cudart=static -arch=sm_89 " +
          "-I/cuda-samples/Common " +
          "/cuda-samples/Samples/0_Introduction/vectorAdd/vectorAdd.cu -o $@",
    exec_properties = {
        "container-image": "docker://us-central1-docker.pkg.dev/gvisor-presubmit/gvisor-presubmit-images/gpu/cuda-tests-12-8_x86_64@sha256:954fe2d7d1075d727bac99cabb8acb4564718aa13f91d139db9c9afba25023ce",
    },
    tags = ["manual"],
    target_compatible_with = [
        "@platforms//cpu:x86_64",
        "@platforms//os:linux",
    ],
)

go_test(
    name = "cuda_vector_add_test",
    size = "small",
    srcs = ["cuda_test.go"],
    data = [
        ":vector_add_binary",
        "//:release",
    ],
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
