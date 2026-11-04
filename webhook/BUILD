load("@bazel_skylib//rules:common_settings.bzl", "string_flag")
load("@rules_img//img:image.bzl", "image_from_binary")
load("@rules_img//img:load.bzl", "image_load")
load("//tools:defs.bzl", "go_binary")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

filegroup(
    name = "go_export_sources",
    srcs = glob(
        ["*.go"],
        exclude = ["*_test.go"],
    ),
    visibility = ["//:__pkg__"],
)

image_from_binary(
    name = "image",
    binary = ":webhook",
    include_runfiles = False,
    path = "/webhook",
    tags = ["manual"],
)

filegroup(
    name = "manifest",
    srcs = [":image"],
    output_group = "root_blob",
    tags = ["manual"],
)

string_flag(
    name = "image_name",
    build_setting_default = "gcr.io/gvisor-presubmit/webhook",
)

image_load(
    name = "load",
    build_settings = {"IMAGE_NAME": ":image_name"},
    image = ":image",
    tag = "{{.IMAGE_NAME}}",
    tags = ["manual"],
)

filegroup(
    name = "archive",
    srcs = [":load"],
    output_group = "tarball",
    tags = ["manual"],
)

go_binary(
    name = "webhook",
    srcs = ["main.go"],
    features = ["fully_static_link"],
    pure = "on",
    deps = ["//webhook/pkg/cli"],
)
