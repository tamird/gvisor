load("@bazel_skylib//rules:common_settings.bzl", "string_flag")
load("@rules_img//img:image.bzl", "image_manifest")
load("@rules_img//img:layer.bzl", "image_layer")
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

image_layer(
    name = "webhook_layer",
    srcs = {"/webhook": ":webhook"},
    include_runfiles = False,
)

image_manifest(
    name = "image",
    entrypoint = ["/webhook"],
    layers = [":webhook_layer"],
    tags = ["manual"],
)

string_flag(
    name = "image_name",
    build_setting_default = "gcr.io/gvisor-presubmit/webhook",
)

image_load(
    name = "image_load",
    build_settings = {"IMAGE_NAME": ":image_name"},
    image = ":image",
    tag = "{{.IMAGE_NAME}}",
    tags = ["manual"],
)

filegroup(
    name = "image_archive",
    srcs = [":image_load"],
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
