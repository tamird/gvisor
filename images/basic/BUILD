load("@rules_img//img:image.bzl", "image_manifest")
load("@rules_img//img:layer.bzl", "file_metadata", "image_layer")
load("//images:img.bzl", "image_outputs", "static_image_binary")
load("//tools:arch.bzl", "arch_genrule")
load("//tools:defs.bzl", "pkg_tar")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

filegroup(
    name = "sources",
    srcs = glob(["**"]),
    visibility = ["//images:__pkg__"],
)

image_manifest(
    name = "alpine",
    base = "@test_alpine",
    tags = ["manual"],
)

image_outputs(
    name = "alpine",
    image = ":alpine",
    image_name = "basic/alpine",
)

image_manifest(
    name = "busybox",
    base = "@test_busybox",
    tags = ["manual"],
)

image_outputs(
    name = "busybox",
    image = ":busybox",
    image_name = "basic/busybox",
)

genrule(
    name = "filecap_cat",
    srcs = ["@filecap_image_packages//coreutils:data"],
    outs = ["filecap/cat"],
    cmd = "$(execpath @bsd_tar_toolchains//:resolved_target_toolchain) -xOf $(location @filecap_image_packages//coreutils:data) ./bin/cat > $@",
    tools = ["@bsd_tar_toolchains//:resolved_target_toolchain"],
)

# Encode CAP_NET_ADMIN in Linux's little-endian vfs_cap_data revision 2, with
# the effective flag set. Declaring the attribute in the archive avoids needing
# CAP_SETFCAP on the build worker; the runtime tests check the loaded attribute.
image_layer(
    name = "filecap_cat_layer",
    srcs = {"/mnt/cat": ":filecap_cat"},
    default_metadata = file_metadata(
        mode = "0755",
        pax_records = {"SCHILY.xattr.security.capability": "\001\000\000\002\000\020\000\000" + "\000" * 12},
    ),
)

image_manifest(
    name = "filecap",
    base = "//images:helper_base",
    env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin"},
    layers = [
        "@filecap_image_packages//:flat",
        ":filecap_cat_layer",
    ],
    tags = ["manual"],
)

image_outputs(
    name = "filecap",
    image = ":filecap",
    image_name = "basic/filecap",
)

arch_genrule(
    name = "filecap_archives",
    src = ":filecap_archive",
    template = "filecap_%s.tar",
)

# The ACL commands resolve the test's named user and group through these files.
image_layer(
    name = "libacl_accounts",
    srcs = {
        "/etc/group": "libacl/group",
        "/etc/passwd": "libacl/passwd",
    },
    default_metadata = file_metadata(mode = "0644"),
)

image_manifest(
    name = "libacl",
    base = "//images:helper_base",
    layers = [
        "@acl_image_packages//:flat",
        ":libacl_accounts",
    ],
    tags = ["manual"],
)

image_outputs(
    name = "libacl",
    image = ":libacl",
    image_name = "basic/libacl",
)

arch_genrule(
    name = "libacl_archives",
    src = ":libacl_archive",
    template = "libacl_%s.tar",
)

# Keep the package's policy defaults while applying the mode set by postinst.
genrule(
    name = "sudoers_file",
    srcs = ["@sudo_image_packages//sudo:data"],
    outs = ["sudoers"],
    cmd = "$(execpath @bsd_tar_toolchains//:resolved_target_toolchain) -xOf $(location @sudo_image_packages//sudo:data) ./etc/sudoers > $@",
    tools = ["@bsd_tar_toolchains//:resolved_target_toolchain"],
)

# Package extraction preserves sudo's setuid mode but does not run useradd or
# pam-auth-update. Declare the test accounts and the Unix PAM profile explicitly.
image_layer(
    name = "sudo_configuration",
    srcs = {
        "/etc/group": "sudo/group",
        "/etc/pam.d/common-account": "sudo/common-account",
        "/etc/pam.d/common-auth": "sudo/common-auth",
        "/etc/pam.d/common-password": "sudo/common-password",
        "/etc/pam.d/common-session": "sudo/common-session",
        "/etc/pam.d/common-session-noninteractive": "sudo/common-session",
        "/etc/passwd": "sudo/passwd",
        "/etc/shadow": "sudo/shadow",
        "/etc/sudoers": ":sudoers_file",
        "/etc/sudoers.d/test-admins": "sudo/test-admins",
    },
    default_metadata = file_metadata(mode = "0644"),
    file_metadata = {
        "/etc/shadow": file_metadata(
            gid = 42,
            mode = "0640",
        ),
        # sudo's postinst sets this mode when installing the package normally.
        "/etc/sudoers": file_metadata(mode = "0440"),
        "/etc/sudoers.d/test-admins": file_metadata(mode = "0440"),
    },
    # The privilege tests use this absolute path; the package installs usr/bin.
    symlinks = {"/bin/whoami": "/usr/bin/whoami"},
)

pkg_tar(
    name = "sudo_home_directories",
    empty_dirs = [
        "home",
        "home/alice",
        "home/bob",
    ],
    mode = "0750",
    modes = {"home": "0755"},
    owners = {
        "home/alice": "1000.1000",
        "home/bob": "1001.1001",
    },
)

image_manifest(
    name = "sudo",
    base = "//images:helper_base",
    layers = [
        "@sudo_image_packages//:flat",
        ":sudo_configuration",
        ":sudo_home_directories",
    ],
    tags = ["manual"],
    user = "alice",
)

image_outputs(
    name = "sudo",
    image = ":sudo",
    image_name = "basic/sudo",
)

arch_genrule(
    name = "sudo_archives",
    src = ":sudo_archive",
    template = "sudo_%s.tar",
)

static_image_binary(
    name = "fsstress_static",
    binary = "@ltp//:fsstress",
)

image_layer(
    name = "fsstress_layer",
    srcs = {
        "/run.sh": "fsstress/run.sh",
        "/usr/bin/fsstress": ":fsstress_static",
        "/usr/share/doc/fsstress/COPYING": "@ltp//:COPYING",
    },
    create_parent_directories = "enabled",
    default_metadata = file_metadata(mode = "0644"),
    file_metadata = {
        "/run.sh": file_metadata(mode = "0755"),
        "/usr/bin/fsstress": file_metadata(mode = "0755"),
    },
    include_runfiles = False,
)

image_manifest(
    name = "fsstress",
    base = "@test_busybox",
    cmd = [],
    entrypoint = ["/run.sh"],
    layers = [":fsstress_layer"],
    tags = ["manual"],
    working_dir = "/",
)

image_outputs(
    name = "fsstress",
    image = ":fsstress",
    image_name = "basic/fsstress",
)

# Load the original config, including Docker's health check, without an OCI
# manifest conversion.
alias(
    name = "mysql",
    actual = select({
        "@platforms//cpu:aarch64": "@test_mysql_arm64",
        "@platforms//cpu:x86_64": "@test_mysql_amd64",
    }),
    tags = ["manual"],
)

image_outputs(
    name = "mysql",
    image = ":mysql",
    image_name = "basic/mysql",
)

image_manifest(
    name = "nginx",
    base = "@test_nginx",
    tags = ["manual"],
)

image_outputs(
    name = "nginx",
    image = ":nginx",
    image_name = "basic/nginx",
)

image_manifest(
    name = "python",
    base = "@test_python",
    entrypoint = [
        "python",
        "-m",
        "http.server",
        "8080",
    ],
    tags = ["manual"],
)

image_outputs(
    name = "python",
    image = ":python",
    image_name = "basic/python",
)

image_manifest(
    name = "redis",
    base = "@test_redis",
    tags = ["manual"],
)

image_outputs(
    name = "redis",
    image = ":redis",
    image_name = "basic/redis",
)

image_outputs(
    name = "benchmark_redis",
    image = ":redis",
    image_name = "benchmarks/redis",
)

# Exercise containerd's resolver mounts through a symlink in the image.
image_layer(
    name = "symlink_resolv_layer",
    symlinks = {"/etc/resolv.conf": "../tmp/resolv.conf"},
)

image_manifest(
    name = "symlink_resolv",
    base = "@test_busybox",
    layers = [":symlink_resolv_layer"],
    tags = ["manual"],
)

image_outputs(
    name = "symlink_resolv",
    image = ":symlink_resolv",
    image_name = "basic/symlink-resolv",
)

# The integration test checks that mounting /tmp preserves image contents.
image_layer(
    name = "tmpfile_layer",
    srcs = {"/tmp/foo/file.txt": "tmpfile/file.txt"},
    create_parent_directories = "enabled",
    default_metadata = file_metadata(mode = "0644"),
    # Keep the base image's sticky /tmp when adding its child directory.
    file_metadata = {"/tmp": file_metadata(mode = "1777")},
)

image_manifest(
    name = "tmpfile",
    base = "@test_alpine",
    layers = [":tmpfile_layer"],
    tags = ["manual"],
)

image_outputs(
    name = "tmpfile",
    image = ":tmpfile",
    image_name = "basic/tmpfile",
)

image_manifest(
    name = "httpd",
    base = "@test_httpd",
    tags = ["manual"],
)

image_outputs(
    name = "httpd",
    image = ":httpd",
    image_name = "basic/httpd",
)

# Loading the pulled manifest directly preserves its complete configuration.
alias(
    name = "tomcat",
    actual = select({
        "@platforms//cpu:aarch64": "@test_tomcat_arm64",
        "@platforms//cpu:x86_64": "@test_tomcat_amd64",
    }),
    tags = ["manual"],
)

image_outputs(
    name = "tomcat",
    image = ":tomcat",
    image_name = "basic/tomcat",
)
