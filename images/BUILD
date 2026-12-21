load("@rules_foreign_cc//foreign_cc:defs.bzl", "make")
load("@rules_img//img:image.bzl", "image_manifest")
load("@rules_img//img:layer.bzl", "file_metadata", "image_layer", "layer_from_tar")
load("@rules_pkg//pkg:mappings.bzl", "pkg_attributes", "pkg_files")
load("//images:img.bzl", "image_outputs")
load("//tools:defs.bzl", "go_binary", "pkg_tar")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

# Include the complete contexts, including files owned by nested packages.
# tools/images.mk remains responsible for architecture selection and hashing.
filegroup(
    name = "sources",
    srcs = glob(["**"]) + [
        "//images/basic:sources",
        "//images/benchmarks:sources",
        "//images/benchmarks/bun-spawn:sources",
        "//images/benchmarks/profile-helper:sources",
        "//images/compatibility:sources",
        "//images/gpu/ollama/client:sources",
    ],
)

# Build the CUDA sample runners with the repository Go toolchain.
# Their former Docker build used CGO_ENABLED=0; preserve that link contract.
go_binary(
    name = "cuda_run_sample",
    srcs = ["gpu/cuda-tests/run_sample.go"],  # keep
    pure = True,
    static = True,
)

go_binary(
    name = "cuda_12_8_run_sample",
    srcs = ["gpu/cuda-tests-12-8/run_sample.go"],  # keep
    pure = True,
    static = True,
)

pkg_files(
    name = "image_programs",
    srcs = [
        ":cuda_12_8_run_sample",
        ":cuda_run_sample",
    ],
    attributes = pkg_attributes(mode = "0755"),
    renames = {
        ":cuda_run_sample": "gpu/cuda-tests/run_sample",
        ":cuda_12_8_run_sample": "gpu/cuda-tests-12-8/run_sample",
    },
)

# Bazel uploads every remote input as executable. Archive metadata preserves
# context modes independently of that input-tree normalization. Keep these
# overrides aligned with tracked executable files when adding context sources.
# https://github.com/bazelbuild/bazel/blob/d84820503/src/main/java/com/google/devtools/build/lib/remote/merkletree/MerkleTree.java#L400
pkg_tar(
    name = "source_contexts",
    srcs = [
        ":image_programs",
        ":sources",
    ],
    mode = "0644",
    modes = {
        "arm-qemu/initramfs/init": "0755",
        "arm-qemu/test.sh": "0755",
        "basic/docker/start-dockerd.sh": "0755",
        "basic/fsstress/run.sh": "0755",
        "benchmarks/ruby/Dockerfile": "0755",
        "benchmarks/ruby/Gemfile": "0755",
        "benchmarks/ruby/config.ru": "0755",
        "benchmarks/ruby/index.erb": "0755",
        "benchmarks/ruby/main.rb": "0755",
        "fuse/gcs/run_test.sh": "0755",
        "gpu/cuda-tests-12-8/run_smoke.sh": "0755",
        "gpu/cuda-tests/run_smoke.sh": "0755",
        "gpu/ollama/bench/pull.sh": "0755",
        "jekyll/build.sh": "0755",
    },
    package_dir = "images",
    strip_prefix = ".",
)

alias(
    name = "alpine_base",
    actual = select({
        "@platforms//cpu:aarch64": "@benchmark_alpine_arm64",
        "@platforms//cpu:x86_64": "@benchmark_alpine_amd64",
    }),
    visibility = ["//images:__subpackages__"],
)

image_outputs(
    name = "benchmark_alpine",
    image = ":alpine_base",
    image_name = "benchmarks/alpine",
)

image_outputs(
    name = "ubi10_init",
    image = select({
        "@platforms//cpu:aarch64": "@test_ubi10_init_arm64",
        "@platforms//cpu:x86_64": "@test_ubi10_init_amd64",
    }),
    image_name = "ubi10-init",
)

image_layer(
    name = "node_runtime_executables",
    srcs = select({
        "@platforms//cpu:aarch64": {
            "/node/out/Release/node": "@node_runtime_arm64//:bin/node",
            "/usr/bin/dumb-init": "@node_runtime_init_aarch64//file",
        },
        "@platforms//cpu:x86_64": {
            "/node/out/Release/node": "@node_runtime_x64//:bin/node",
            "/usr/bin/dumb-init": "@node_runtime_init_x86_64//file",
        },
    }),
    create_parent_directories = "enabled",
    default_metadata = file_metadata(mode = "0755"),
    include_runfiles = False,
    tags = ["manual"],
)

_NODE_FIXTURE_TOOLS = {
    "aarch64": ("@node_runtime_arm64", "@node_fixture_python_arm64"),
    "x86_64": ("@node_runtime_x64", "@node_fixture_python_amd64"),
}

[
    make(
        name = "node_runtime_fixtures_" + arch,
        args = ['-f "$$EXT_BUILD_ROOT$$/$(execpath :node-runtime-fixtures.mk)"'],
        build_data = [
            "node-runtime-fixtures.mk",
            "node_runtime_fixtures.py",
            "@node_runtime_headers//:headers",
            "@node_runtime_npm//:archives",
            "@node_runtime_headers//:include/node/node.h",
            node + "//:bin/node",
            node + "//:node_gyp",
            python + "//:bin/python3",
            python + "//:files",
        ],
        env = {
            "FIXTURE_SCRIPT": "$$EXT_BUILD_ROOT$$/$(execpath :node_runtime_fixtures.py)",
            "NODE": "$$EXT_BUILD_ROOT$$/$(execpath " + node + "//:bin/node)",
            "NODE_NPM_ARCHIVES": "$(execpaths @node_runtime_npm//:archives)",
            "NODE_HEADER": "$$EXT_BUILD_ROOT$$/$(execpath @node_runtime_headers//:include/node/node.h)",
            "PYTHON": "$$EXT_BUILD_ROOT$$/$(execpath " + python + "//:bin/python3)",
        },
        exec_compatible_with = [
            "@platforms//cpu:" + arch,
            "@platforms//os:linux",
        ],
        lib_source = "@node_runtime_tests//:fixture_sources",
        out_data_files = ["fixtures.tar"],
        out_headers_only = True,
        out_include_dir = "",
        tags = ["manual"],
        target_compatible_with = [
            "@platforms//cpu:" + arch,
            "@platforms//os:linux",
        ],
        targets = ["fixtures"],
    )
    for arch, (node, python) in _NODE_FIXTURE_TOOLS.items()
]

layer_from_tar(
    name = "node_runtime_fixture_layer",
    src = select({
        "@platforms//cpu:" + arch: ":node_runtime_fixtures_" + arch
        for arch in _NODE_FIXTURE_TOOLS
    }),
    tags = ["manual"],
)

# The release executable's config also drives tests that compare process.config
# against the configure output.
image_layer(
    name = "node_runtime_config_layer",
    srcs = {"/node/config.gypi": "@node_runtime_headers//:include/node/config.gypi"},
    default_metadata = file_metadata(mode = "0644"),
    include_runfiles = False,
    tags = ["manual"],
)

image_manifest(
    name = "node_runtime",
    base = "@test_python",
    cmd = [],
    entrypoint = ["/usr/bin/dumb-init"],
    layers = [
        "@node_runtime_tests//:tests",
        ":node_runtime_config_layer",
        ":node_runtime_executables",
        ":node_runtime_fixture_layer",
    ],
    tags = ["manual"],
    target_compatible_with = ["@platforms//os:linux"],
    working_dir = "/node",
)

filegroup(
    name = "runtime_nodejs26_manifest",
    srcs = [":node_runtime"],
    output_group = "root_blob",
    tags = ["manual"],
    visibility = ["//test/runtimes:__pkg__"],
)

image_outputs(
    name = "runtime_nodejs26",
    archive_visibility = ["//test/runtimes:__pkg__"],
    image = ":node_runtime",
    image_name = "runtimes/nodejs26.15.1",
)
