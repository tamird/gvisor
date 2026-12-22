load("//tools:defs.bzl", "go_binary", "go_test", "proto_library")
load("//tools/bazeldefs:exec.bzl", "CONTAINER_IMAGE", "HERMETIC_CONTAINER_IMAGE", "WORKLOAD_ISOLATION_TYPE")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

proto_library(
    name = "spawn",
    srcs = ["spawn.proto"],
    deps = [
        "@com_google_protobuf//:duration_proto",
        "@com_google_protobuf//:timestamp_proto",
    ],
)

# Checks the execution log of a build with --config=hermetic_<arch>.
go_binary(
    name = "hermeticcheck",
    srcs = ["main.go"],
    args = [
        "-zstd=$(rootpath @llvm_zstd//:zstd_cli)",
        "-image=" + HERMETIC_CONTAINER_IMAGE,
        "-isolation=" + WORKLOAD_ISOLATION_TYPE,
        # The rules that the has_host_tools patches in MODULE.bazel mark.
        # The go_tool_binary targets are in the repositories of the go_sdk extension.
        "-allow=GoToolchainBinaryBuild,@@rules_go++go_sdk+," + CONTAINER_IMAGE,
        "-allow=ProtocAuthenticityCheck,@@protobuf+//," + CONTAINER_IMAGE,
        # The nogo objdump target requires has_host_tools (see tools/nogo/BUILD).
        # TODO(https://github.com/bazel-contrib/rules_go/pull/4772): Remove.
        "-allow=GoObjdump,//tools/nogo:objdump," + CONTAINER_IMAGE,
    ],
    data = ["@llvm_zstd//:zstd_cli"],
    pure = True,
    tags = ["hermetic"],
    deps = [
        ":spawn_go_proto",
        "@org_golang_google_protobuf//encoding/protodelim:go_default_library",
    ],
)

go_test(
    name = "hermeticcheck_test",
    size = "small",
    srcs = [
        "main.go",
        "main_test.go",
    ],
    args = ["-test_zstd=$(rootpath @llvm_zstd//:zstd_cli)"],
    data = ["@llvm_zstd//:zstd_cli"],
    tags = ["hermetic"],
    deps = [
        ":spawn_go_proto",
        "@org_golang_google_protobuf//encoding/protodelim:go_default_library",
        "@org_golang_google_protobuf//encoding/protowire:go_default_library",
    ],
)

# Needs a shell, so that it fails to build with --config=hermetic_<arch>. CI
# checks that it fails, which shows that the executors use the hermetic image.
genrule(
    name = "canary",
    outs = ["canary.txt"],
    cmd = "echo canary >$@",
    tags = ["manual"],
)
