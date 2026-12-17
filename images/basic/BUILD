load("@rules_img//img:image.bzl", "image_manifest")
load("@rules_img//img:layer.bzl", "file_metadata", "image_layer")
load("@rules_shell//shell:sh_test.bzl", "sh_test")
load("//images:img.bzl", "image_outputs", "static_image_binary")
load("//tools:defs.bzl", "requires_cap_sys_admin")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

filegroup(
    name = "sources",
    srcs = glob(["**"]),
    visibility = ["//images:__pkg__"],
)

image_manifest(
    name = "alpine",
    base = "@test_alpine",
    tags = ["manual"],
)

image_outputs(
    name = "alpine",
    image = ":alpine",
    image_name = "basic/alpine",
)

image_manifest(
    name = "ubuntu",
    base = "@test_ubuntu",
    tags = ["manual"],
)

image_outputs(
    name = "ubuntu",
    image = ":ubuntu",
    image_name = "basic/ubuntu",
)

image_manifest(
    name = "busybox",
    base = "@test_busybox",
    tags = ["manual"],
)

image_outputs(
    name = "busybox",
    image = ":busybox",
    image_name = "basic/busybox",
)

static_image_binary(
    name = "fsstress_static",
    binary = "@ltp//:fsstress",
)

image_layer(
    name = "fsstress_layer",
    srcs = {
        "/run.sh": "fsstress/run.sh",
        "/usr/bin/fsstress": ":fsstress_static",
        "/usr/share/doc/fsstress/COPYING": "@ltp//:COPYING",
    },
    create_parent_directories = "enabled",
    default_metadata = file_metadata(mode = "0644"),
    file_metadata = {
        "/run.sh": file_metadata(mode = "0755"),
        "/usr/bin/fsstress": file_metadata(mode = "0755"),
    },
    include_runfiles = False,
)

image_manifest(
    name = "fsstress",
    base = "@test_busybox",
    cmd = [],
    entrypoint = ["/run.sh"],
    layers = [":fsstress_layer"],
    tags = ["manual"],
    working_dir = "/",
)

image_outputs(
    name = "fsstress",
    image = ":fsstress",
    image_name = "basic/fsstress",
)

# Load the original config, including Docker's health check, without an OCI
# manifest conversion.
alias(
    name = "mysql",
    actual = select({
        "@platforms//cpu:aarch64": "@test_mysql_arm64",
        "@platforms//cpu:x86_64": "@test_mysql_amd64",
    }),
    tags = ["manual"],
)

image_outputs(
    name = "mysql",
    image = ":mysql",
    image_name = "basic/mysql",
)

image_manifest(
    name = "nginx",
    base = "@test_nginx",
    tags = ["manual"],
)

image_outputs(
    name = "nginx",
    image = ":nginx",
    image_name = "basic/nginx",
)

image_manifest(
    name = "python",
    base = "@test_python",
    entrypoint = [
        "python",
        "-m",
        "http.server",
        "8080",
    ],
    tags = ["manual"],
)

image_outputs(
    name = "python",
    image = ":python",
    image_name = "basic/python",
)

image_manifest(
    name = "redis",
    base = "@test_redis",
    tags = ["manual"],
)

image_outputs(
    name = "redis",
    image = ":redis",
    image_name = "basic/redis",
)

image_outputs(
    name = "benchmark_redis",
    image = ":redis",
    image_name = "benchmarks/redis",
)

# Exercise containerd's resolver mounts through a symlink in the image.
image_layer(
    name = "symlink_resolv_layer",
    symlinks = {"/etc/resolv.conf": "../tmp/resolv.conf"},
)

image_manifest(
    name = "symlink_resolv",
    base = "@test_busybox",
    layers = [":symlink_resolv_layer"],
    tags = ["manual"],
)

image_outputs(
    name = "symlink_resolv",
    image = ":symlink_resolv",
    image_name = "basic/symlink-resolv",
)

# The integration test checks that mounting /tmp preserves image contents.
image_layer(
    name = "tmpfile_layer",
    srcs = {"/tmp/foo/file.txt": "tmpfile/file.txt"},
    create_parent_directories = "enabled",
    default_metadata = file_metadata(mode = "0644"),
    # Keep the base image's sticky /tmp when adding its child directory.
    file_metadata = {"/tmp": file_metadata(mode = "1777")},
)

image_manifest(
    name = "tmpfile",
    base = "@test_alpine",
    layers = [":tmpfile_layer"],
    tags = ["manual"],
)

image_outputs(
    name = "tmpfile",
    image = ":tmpfile",
    image_name = "basic/tmpfile",
)

image_manifest(
    name = "httpd",
    base = "@test_httpd",
    tags = ["manual"],
)

image_outputs(
    name = "httpd",
    image = ":httpd",
    image_name = "basic/httpd",
)

# Loading the pulled manifest directly preserves its complete configuration.
alias(
    name = "tomcat",
    actual = select({
        "@platforms//cpu:aarch64": "@test_tomcat_arm64",
        "@platforms//cpu:x86_64": "@test_tomcat_amd64",
    }),
    tags = ["manual"],
)

image_outputs(
    name = "tomcat",
    image = ":tomcat",
    image_name = "basic/tomcat",
)

_OWNED_DAEMON_EXEC_PROPERTIES = requires_cap_sys_admin() | {
    "test.EstimatedCPU": "4",
    "test.EstimatedFreeDiskBytes": "12GB",
    "test.EstimatedMemory": "4GB",
    "test.container-image": "docker://gcr.io/flame-public/rbe-ubuntu22-04@sha256:0d84a80bb0fc36ba5381942adcf6493249594dcc9044845c617b78c9b621cae3",
    "test.init-dockerd": "false",
    "test.network": "off",
    "test.recycle-runner": "false",
}

sh_test(
    name = "owned_daemon_preflight",
    size = "large",
    srcs = ["owned_daemon_preflight.sh"],
    args = [
        "$(rootpath //test/root:root_test)",
        "$(rootpath :alpine_archive)",
        "$(rootpath :ubuntu_archive)",
    ],
    data = [
        ":alpine_archive",
        ":ubuntu_archive",
        "//:release",
        "//test/root:root_test",
    ],
    exec_properties = _OWNED_DAEMON_EXEC_PROPERTIES,
    tags = ["manual"],
)

sh_test(
    name = "owned_daemon_exec_test",
    srcs = ["owned_daemon_preflight.sh"],
    args = [
        "$(rootpath //test/e2e:integration_test)",
        "$(rootpath :alpine_archive)",
        "--",
        "-test.run=^TestExecCapabilities$$",
    ],
    data = [
        ":alpine_archive",
        "//:release",
        "//test/e2e:integration_test",
    ],
    exec_properties = _OWNED_DAEMON_EXEC_PROPERTIES,
    target_compatible_with = select({
        "//tools/bazeldefs:rbe": ["@platforms//cpu:x86_64"],
        "//conditions:default": ["@platforms//:incompatible"],
    }),
)
