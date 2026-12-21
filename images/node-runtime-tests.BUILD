load("@rules_pkg//pkg:mappings.bzl", "pkg_attributes", "pkg_files", "strip_prefix")
load("@rules_pkg//pkg:tar.bzl", "pkg_tar")

pkg_files(
    name = "test_sources",
    srcs = glob([
        "test/**",
        "tools/**",
    ]),
    attributes = pkg_attributes(mode = "0644"),
    strip_prefix = strip_prefix.from_pkg(),
)

pkg_tar(
    name = "tests",
    srcs = [":test_sources"],
    package_dir = "/node",
    visibility = ["//visibility:public"],
)
