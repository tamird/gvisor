load("@rules_python//python:defs.bzl", "py_test")
load(":router.bzl", "static_router")

static_router(
    name = "router",
    srcs = ["router.c"],
    linkopts = ["-static"],
)

py_test(
    name = "forwarding_test",
    size = "large",
    srcs = ["forwarding_test.py"],
    args = ["$(rootpath :router)"],
    data = [":router", "//:release"],
    exec_properties = {
        "test.container-image": "docker://docker.io/istio/base@sha256:cab6852ff5ae39349136f41af6ee892a228c8fb9634ec25e7550bd9b517a7a93",
        "test.dockerUser": "root",
        "test.workload-isolation-type": "firecracker",
    },
    tags = ["manual"],
)
