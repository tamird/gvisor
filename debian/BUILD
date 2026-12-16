load("@bazel_skylib//rules:write_file.bzl", "write_file")
load("@rules_img//img:image.bzl", "image_manifest")
load("@rules_img//img:layer.bzl", "layer_from_tar")
load("@rules_img//img:load.bzl", "image_load")
load("@rules_shell//shell:sh_test.bzl", "sh_test")
load("//tools:arch.bzl", "select_arch")
load("//tools:defs.bzl", "pkg_deb", "pkg_tar", "version")
load("//tools:release.bzl", "SIDECARS", "release_archives", "release_layout", "release_tars")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

pkg_tar(
    name = "debian-gvisor-bin",
    files = SIDECARS,
    mode = "0755",
    package_dir = "/usr/bin/gvisor-bin",
)

pkg_tar(
    name = "debian-bin",
    srcs = [
        "//runsc",
        "//shim:containerd-shim-runsc-v1",
    ],
    mode = "0755",
    package_dir = "/usr/bin",
)

pkg_tar(
    name = "debian-data",
    extension = "tar.gz",
    deps = [
        ":debian-bin",
        ":debian-gvisor-bin",
        "//shim:config",
    ],
)

genrule(
    name = "generate-changelog",
    srcs = [version],
    outs = ["changelog"],
    cmd = "VERSION=$$(cat $(SRCS)); printf 'runsc (%s) unstable; urgency=medium\\n\\n  * See https://gvisor.dev/docs/ for release details.\\n\\n -- The gVisor Authors <gvisor-dev@googlegroups.com>  Thu, 01 Jan 1970 00:00:00 +0000\\n' \"$$VERSION\" > \"$@\"",
)

pkg_deb(
    name = "debian",
    architecture = select_arch(
        amd64 = "amd64",
        arm64 = "arm64",
    ),
    changelog = ":changelog",
    conffiles = [
        "/etc/containerd/runsc.toml",
    ],
    data = ":debian-data",
    # Note that the description_file will be flatten (all newlines removed),
    # and therefore it is kept to a simple one-line description. The expected
    # format for debian packages is "short summary\nLonger explanation of
    # tool." and this is impossible with the flattening.
    description_file = "description",
    homepage = "https://gvisor.dev/",
    maintainer = "The gVisor Authors <gvisor-dev@googlegroups.com>",
    package = "runsc",
    package_file_name = "runsc.deb",
    postinst = "postinst.sh",
    version_file = version,
    visibility = [
        "//visibility:public",
    ],
)

# The containerd shim must be at the top level because containerd finds it
# through PATH. runsc finds its sidecars under gvisor-bin next to itself.
RELEASE_TAR_EXTRA_BINS = {
    "//shim:containerd-shim-runsc-v1": "containerd-shim-runsc-v1",
}

# The staged-archive check needs filenames without configuring the binaries.
write_file(
    name = "release-members",
    out = "release-members.txt",
    content = sorted(release_layout("default", RELEASE_TAR_EXTRA_BINS).values()),
)

# Downloadable bzip2 and zstd archives of the uninstrumented release.
release_tars(
    name = "gvisor-release",
    basename = "gvisor",
    bins = RELEASE_TAR_EXTRA_BINS,
    flavor = "default",
    visibility = ["//visibility:public"],
)

filegroup(
    name = "release-packages",
    srcs = [
        ":debian",
        ":gvisor-release-tar-bz2",
        ":gvisor-release-tar-zstd",
    ],
)

release_archives(
    name = "release-archives",
    packages = ":release-packages",
    tags = ["manual"],
)

# Release tarballs of instrumented gVisor builds, for fuzzing and testing.
# Same installed paths as the regular release tarballs.

# Go coverage instrumentation (kcov), e.g. for syzkaller.
release_tars(
    name = "gvisor-release-coverage",
    bins = RELEASE_TAR_EXTRA_BINS,
    flavor = "coverage",
)

# Go race detector.
release_tars(
    name = "gvisor-release-race",
    bins = RELEASE_TAR_EXTRA_BINS,
    flavor = "race",
)

# Go coverage instrumentation (kcov) and race detector.
release_tars(
    name = "gvisor-release-race-coverage",
    bins = RELEASE_TAR_EXTRA_BINS,
    flavor = "race-coverage",
)

# APT extraction skips maintainer scripts and update-alternatives.
pkg_tar(
    name = "signing_tools_layout",
    empty_dirs = ["tmp"],
    modes = {"tmp": "01777"},
    symlinks = {
        "bin/sh": "/bin/bash",
        "usr/bin/awk": "/usr/bin/mawk",
    },
    tags = ["manual"],
)

layer_from_tar(
    name = "signing_tools_packages",
    src = "@release_tools//:flat",
    tags = ["manual"],
)

layer_from_tar(
    name = "signing_tools_links",
    src = ":signing_tools_layout",
    tags = ["manual"],
)

image_manifest(
    name = "signing_tools_image",
    entrypoint = ["/bin/bash"],
    env = {
        "LC_ALL": "C",
        "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
    },
    layers = [
        ":signing_tools_packages",
        ":signing_tools_links",
    ],
    platform = "//tools/bazeldefs:linux_amd64",
    tags = ["manual"],
    working_dir = "/workspace",
)

image_load(
    name = "signing_tools",
    image = ":signing_tools_image",
    tag = "gvisor.dev/images/release-tools:qualification",
    tags = ["manual"],
)

filegroup(
    name = "signing_tools_archive",
    srcs = [":signing_tools"],
    output_group = "tarball",
    tags = ["manual"],
)

sh_test(
    name = "signing_test",
    size = "medium",
    srcs = ["signing_test.sh"],
    args = [
        "$(rootpath :signing_tools_archive)",
        "$(rootpath :make_test_key.sh)",
        "$(rootpath //tools:make_release.sh)",
        "$(rootpath @jq//:jq)",
        "$(rootpaths :release-archives)",
    ],
    data = [
        "make_test_key.sh",
        ":release-archives",
        ":signing_tools_archive",
        "//tools:make_apt.sh",
        "//tools:make_release.sh",
        "@jq//:jq",
    ],
    exec_properties = {
        # Firecracker starts Docker from the test image. Use the same image as
        # BuildBuddy's Docker fixture.
        # https://github.com/buildbuddy-io/buildbuddy/blob/e90ce9821/enterprise/server/remote_execution/containers/docker/BUILD
        "test.container-image": "docker://gcr.io/flame-public/rbe-ubuntu20-04@sha256:09261f2019e9baa7482f7742cdee8e9972a3971b08af27363a61816b2968f622",
        "test.dockerUser": "root",
        "test.init-dockerd": "true",
        "test.workload-isolation-type": "firecracker",
    },
    # The host Docker daemon must be able to resolve the bind source.
    tags = [
        "manual",
        "no-sandbox",
    ],
    target_compatible_with = [
        "@platforms//cpu:x86_64",
        "@platforms//os:linux",
    ],
)
