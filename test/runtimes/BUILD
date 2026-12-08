load("//test/runtimes:defs.bzl", "runtime_test")
load("//tools:defs.bzl", "bzl_library", "more_shards", "most_shards")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

# Preserve the public CI partition counts in both filesystem modes.
runtime_test(
    name = "go1.22",
    archive = "//images:go_runtime_archive",
    exclude_file = "exclude/go1.22.csv",
    lang = "go",
    partitions = 10,
    shard_count = more_shards,
)

runtime_test(
    name = "java21",
    archive = "//images:java_runtime_archive",
    batch = 100,
    exclude_file = "exclude/java21.csv",
    lang = "java",
    partitions = 40,
    shard_count = most_shards,
)

runtime_test(
    name = "nodejs22.2.0",
    archive = "//images:nodejs_runtime_archive",
    exclude_file = "exclude/nodejs22.2.0.csv",
    lang = "nodejs",
    # The large-Blob test exceeds the default 4GB VM budget.
    memory = "8GB",
    partitions = 10,
    shard_count = most_shards,
)

runtime_test(
    name = "php8.5.11",
    archive = "//images:php_runtime_archive",
    lang = "php",
    partitions = 2,
    shard_count = more_shards,
)

runtime_test(
    name = "python3.12.3",
    archive = "//images:python_runtime_archive",
    exclude_file = "exclude/python.csv",
    lang = "python",
    partitions = 2,
    shard_count = more_shards,
)

test_suite(
    name = "directfs_tests",
    tags = ["manual"],
    tests = [
        ":go1.22_directfs",
        ":java21_directfs",
        ":nodejs22.2.0_directfs",
        ":php8.5.11_directfs",
        ":python3.12.3_directfs",
    ],
)

test_suite(
    name = "goferfs_tests",
    tags = ["manual"],
    tests = [
        ":go1.22_goferfs",
        ":java21_goferfs",
        ":nodejs22.2.0_goferfs",
        ":php8.5.11_goferfs",
        ":python3.12.3_goferfs",
    ],
)

bzl_library(
    name = "defs_bzl",
    srcs = ["defs.bzl"],
    visibility = ["//visibility:private"],
    deps = [
        "//tools:defs_bzl",
        "@bazel_skylib//lib:shell",
    ],
)
