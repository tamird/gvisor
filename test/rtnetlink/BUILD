load("//test/runner:defs.bzl", "syscall_test")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

# This image provides iproute2 and OpenBSD netcat for the shell tests.
# https://github.com/istio/istio/blob/1d6649895/docker/Dockerfile.base
_NETWORK_TEST_PROPERTIES = {
    "test.container-image": "docker://docker.io/istio/base@sha256:cab6852ff5ae39349136f41af6ee892a228c8fb9634ec25e7550bd9b517a7a93",
}

syscall_test(
    size = "small",
    container = True,
    overlay = True,
    rbe_test_properties = _NETWORK_TEST_PROPERTIES,
    save = False,
    test = "//test/rtnetlink/linux:veth_test",
    use_tmpfs = True,
)

syscall_test(
    size = "small",
    container = True,
    overlay = True,
    rbe_test_properties = _NETWORK_TEST_PROPERTIES,
    save = False,
    test = "//test/rtnetlink/linux:bridge_test",
    use_tmpfs = True,
)

syscall_test(
    size = "small",
    container = True,
    overlay = True,
    rbe_test_properties = _NETWORK_TEST_PROPERTIES,
    save = False,
    test = "//test/rtnetlink/linux:setlink_test",
    use_tmpfs = True,
)

syscall_test(
    size = "small",
    container = True,
    overlay = True,
    rbe_test_properties = _NETWORK_TEST_PROPERTIES,
    save = False,
    test = "//test/rtnetlink/linux:route_test",
    use_tmpfs = True,
)
