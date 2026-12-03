load("//test/runner:defs.bzl", "syscall_test")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

syscall_test(
    size = "small",
    container = True,
    overlay = True,
    save = False,
    test = "//test/rtnetlink/linux:veth_test",
    use_tmpfs = True,
)

syscall_test(
    size = "small",
    container = True,
    overlay = True,
    save = False,
    exec_properties = {
        "test.Arch": "arm64",
        "test.container-image": "docker://docker.io/istio/base@sha256:cab6852ff5ae39349136f41af6ee892a228c8fb9634ec25e7550bd9b517a7a93",
        "test.dockerUser": "root",
        "test.network-enable-ipv6": "true",
        "test.workload-isolation-type": "firecracker",
    },
    test = "//test/rtnetlink/linux:bridge_test",
    use_tmpfs = True,
)

syscall_test(
    size = "small",
    container = True,
    overlay = True,
    save = False,
    test = "//test/rtnetlink/linux:setlink_test",
    use_tmpfs = True,
)

syscall_test(
    size = "small",
    container = True,
    overlay = True,
    save = False,
    test = "//test/rtnetlink/linux:route_test",
    use_tmpfs = True,
)
