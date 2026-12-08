"""Test image archives and contexts for the Make image targets."""

load("@rules_img//img:load.bzl", "image_load")
load("@rules_pkg//pkg:mappings.bzl", "pkg_files")
load("//tools:defs.bzl", "pkg_tar")

def image_archive(name, image, image_name, visibility = None):
    """Exposes the pinned image as a Docker-save archive."""
    image_load(
        name = name + "_load",
        image = image,
        tag = "gvisor.dev/images/%s:latest" % image_name,
        tags = ["manual"],
    )
    native.filegroup(
        name = name + "_archive",
        srcs = [":" + name + "_load"],
        output_group = "tarball",
        visibility = visibility,
        tags = ["manual"],
    )

def image_outputs(name, image, image_name):
    """Exposes a Docker-save archive and Make's content-addressed context."""
    image_archive(name, image, image_name)
    pkg_files(
        name = name + "_files",
        srcs = [":" + name + "_archive"],
        renames = {":" + name + "_archive": "image.tar"},
    )
    pkg_tar(
        name = name + "_context",
        srcs = [":" + name + "_files"],
        package_dir = "images/" + image_name,
    )
