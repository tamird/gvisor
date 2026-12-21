load("@rules_pkg//pkg:mappings.bzl", "pkg_attributes", "pkg_files", "strip_prefix")
load("@rules_pkg//pkg:tar.bzl", "pkg_tar")

exports_files([
    "tools/doc/package-lock.json",
    "tools/eslint/package-lock.json",
])

# The run-script fixtures are invoked as executables, and the WASI cases
# distinguish symlinks from regular files.
_WASI_SYMLINKS = {
    "test/fixtures/wasi/subdir/input_link.txt": "../input.txt",
    "test/fixtures/wasi/subdir/outside.txt": "../../outside.txt",
}

_EXECUTABLE_TEST_FILES = glob([
    "test/fixtures/run-script/node_modules/.bin/*",
]) + [
    "test/fixtures/es-modules/extensionless-esm-commonjs/script",
    "test/fixtures/es-modules/extensionless-esm-module/script",
    "test/fixtures/postject-copy/node_modules/postject/dist/cli.js",
]

pkg_files(
    name = "test_executables",
    srcs = _EXECUTABLE_TEST_FILES,
    attributes = pkg_attributes(mode = "0755"),
    strip_prefix = strip_prefix.from_pkg(),
)

pkg_files(
    name = "test_sources",
    srcs = glob(
        [
            "benchmark/**",
            "deps/corepack/**",
            "deps/npm/**",
            "doc/**",
            "lib/**",
            "src/**",
            "test/**",
            "tools/**",
        ],
        exclude = _WASI_SYMLINKS.keys() + _EXECUTABLE_TEST_FILES,
    ),
    attributes = pkg_attributes(mode = "0644"),
    strip_prefix = strip_prefix.from_pkg(),
)

pkg_tar(
    name = "tests",
    srcs = [
        ":test_executables",
        ":test_sources",
    ],
    package_dir = "/node",
    symlinks = _WASI_SYMLINKS,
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
