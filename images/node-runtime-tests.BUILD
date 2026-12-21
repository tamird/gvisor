load("@rules_pkg//pkg:mappings.bzl", "pkg_attributes", "pkg_files", "strip_prefix")
load("@rules_pkg//pkg:tar.bzl", "pkg_tar")

exports_files([
    "tools/doc/package-lock.json",
    "tools/eslint/package-lock.json",
])

pkg_files(
    name = "test_sources",
    srcs = glob([
        "benchmark/**",
        "deps/corepack/**",
        "deps/npm/**",
        "doc/**",
        "lib/**",
        "src/**",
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

filegroup(
    name = "fixture_sources",
    srcs = [
        "LICENSE",
        "doc/api/addons.md",
        "tools/build_addons.py",
    ] + glob([
        "deps/openssl/openssl/include/**",
        "deps/sqlite/**",
        "src/**",
        "test/addons/**",
        "test/ffi/**",
        "test/js-native-api/**",
        "test/node-api/**",
        "test/sqlite/**",
        "tools/doc/**",
        "tools/eslint/**",
    ]),
    visibility = ["//visibility:public"],
)
