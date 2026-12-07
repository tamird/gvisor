load("@rules_oci//oci:defs.bzl", "oci_load")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

oci_load(
    name = "images_basic_alpine_amd64",
    image = "@docker_image_basic_alpine_amd64",
    repo_tags = ["gvisor.dev/images/basic/alpine:latest"],
    tags = ["manual"],
)

filegroup(
    name = "images_basic_alpine_amd64_tar",
    srcs = [":images_basic_alpine_amd64"],
    output_group = "tarball",
    tags = ["manual"],
    visibility = ["//test/rbe:__pkg__"],
)
