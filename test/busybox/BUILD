load(":defs.bzl", "busybox_bin")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

# Programs for tests that run commands in a sandbox. A test mounts this
# directory at /bin, so that the commands do not come from the machine that
# runs the test.
busybox_bin(
    name = "bin",
    testonly = True,
    architecture = select({
        "//tools/bazeldefs:amd64": "amd64",
        "//tools/bazeldefs:arm64": "arm64",
    }),
    image = "@test_busybox",
    programs = [
        "basename",
        "cat",
        "dmesg",
        "echo",
        "env",
        "hostname",
        "id",
        "ls",
        "mkdir",
        "nc",
        "pwd",
        "sh",
        "sleep",
        "touch",
        "tr",
    ],
    visibility = [
        "//examples/sandboxexec:__subpackages__",
        "//sandboxexec:__subpackages__",
    ],
)
