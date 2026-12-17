load("//tools:defs.bzl", "cc_binary", "go_library", "go_test", "select_gtest")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

go_library(
    name = "gtest",
    srcs = ["gtest.go"],
    visibility = ["//:sandbox"],
)

cc_binary(
    name = "discovery_fixture",
    testonly = True,
    srcs = ["discovery_fixture.cc"],
    deps = select_gtest() + ["//test/util:test_main"],
)

go_test(
    name = "gtest_test",
    size = "small",
    srcs = ["gtest_test.go"],
    data = [":discovery_fixture"],
    library = ":gtest",
    deps = ["//pkg/test/testutil"],
)
