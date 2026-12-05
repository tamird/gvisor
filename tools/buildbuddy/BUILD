load("@rules_python//python:py_binary.bzl", "py_binary")
load("@rules_python//python:py_library.bzl", "py_library")
load("@rules_python//python:py_test.bzl", "py_test")
load("@rules_shell//shell:sh_test.bzl", "sh_test")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

py_binary(
    name = "credential_helper",
    srcs = ["credential_helper.py"],
    visibility = ["//visibility:public"],
)

py_library(
    name = "credential_helper_lib",
    srcs = ["credential_helper.py"],
    imports = ["."],
)

py_test(
    name = "credential_helper_test",
    srcs = ["credential_helper_test.py"],
    deps = [":credential_helper_lib"],
)

[
    sh_test(
        name = "do_" + user + "_worker_test",
        srcs = ["do_worker_probe.sh"],
        args = [user],
        exec_properties = {
            "test.dockerUser": user,
            "test.workload-isolation-type": "firecracker",
        } | ({
            "test.container-image": "docker://docker.io/istio/base@sha256:cab6852ff5ae39349136f41af6ee892a228c8fb9634ec25e7550bd9b517a7a93",
        } if user == "root" else {}),
        tags = ["manual"],
    )
    for user in ["nobody", "root"]
]
