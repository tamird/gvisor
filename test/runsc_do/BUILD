load("@rules_shell//shell:sh_test.bzl", "sh_test")
load("//tools:defs.bzl", "requires_cap_sys_admin")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

_VARIANTS = {
    "root": "root",
    "rootless": "nobody",
    "rootless_network_none": "nobody",
}

[
    sh_test(
        name = variant + "_test",
        srcs = ["smoke.sh"],
        args = [variant],
        data = ["//:release"],
        exec_properties = requires_cap_sys_admin() | {
            "test.dockerUser": user,
            "test.network": "off",
        } | ({
            # The rootful case sets up a veth and NAT using ip and iptables.
            "test.container-image": "docker://docker.io/istio/base@sha256:cab6852ff5ae39349136f41af6ee892a228c8fb9634ec25e7550bd9b517a7a93",
            "test.env-overrides": "RUNSC_DO_PRIVATE_ROUTE=1",
        } if variant == "root" else {}),
        tags = ["manual"],
    )
    for variant, user in _VARIANTS.items()
]

test_suite(
    name = "smoke_tests",
    tags = ["manual"],
    tests = [variant + "_test" for variant in _VARIANTS],
)
