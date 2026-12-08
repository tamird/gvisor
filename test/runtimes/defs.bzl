"""Defines a rule for runtime test targets."""

load("@bazel_skylib//lib:shell.bzl", "shell")
load("//tools:defs.bzl", "go_test", "local_test_tags")

def _runtime_test_impl(ctx):
    # Construct arguments.
    args = [
        "--lang",
        ctx.attr.lang,
        "--image",
        ctx.attr.image,
        "--batch",
        str(ctx.attr.batch),
    ]
    if ctx.attr.exclude_file:
        args += [
            "--exclude_file",
            ctx.files.exclude_file[0].short_path,
        ]

    files = ctx.files._runner + ctx.files.exclude_file + ctx.files._proctor + ctx.files._runsc
    if ctx.file.image_archive:
        config = ctx.actions.declare_file(ctx.label.name + ".json")
        ctx.actions.write(config, json.encode({
            "runsc": "release/runsc",
            "images": [ctx.file.image_archive.short_path],
            "runtime_args": [
                "--platform=systrap",
                "--watchdog-action=panic",
                "--directfs=" + str(ctx.attr.directfs).lower(),
            ],
        }))
        args += ["--docker_test_config", config.short_path]
        files += [config, ctx.file.image_archive]

    # Build a runner.
    runner = ctx.actions.declare_file("%s-executer" % ctx.label.name)
    runner_content = "\n".join([
        "#!/bin/bash",
        "exec %s %s \"$@\"\n" % (
            shell.quote(ctx.executable._runner.short_path),
            " ".join([shell.quote(arg) for arg in args]),
        ),
    ])
    ctx.actions.write(runner, runner_content, is_executable = True)

    # Return the runner.
    providers = [DefaultInfo(
        executable = runner,
        runfiles = ctx.runfiles(
            files = files,
            collect_default = True,
            collect_data = True,
        ),
    )]
    if ctx.file.image_archive:
        # The worker image installs iptables and related tools under sbin.
        providers.append(RunEnvironmentInfo(environment = {
            # All physical partitions reproduce the installed target's shard offset.
            "GVISOR_TEST_SHARD_KEY": "//%s:%s" % (ctx.label.package, ctx.attr.image),
            "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        }))
    return providers

_runtime_attrs = {
    "image_archive": attr.label(allow_single_file = True),
    "directfs": attr.bool(),
    "image": attr.string(
        mandatory = False,
    ),
    "lang": attr.string(
        mandatory = True,
    ),
    "exclude_file": attr.label(
        mandatory = False,
        allow_single_file = True,
    ),
    "batch": attr.int(
        default = 50,
        mandatory = False,
    ),
    "_runner": attr.label(
        default = "//test/runtimes/runner:runner",
        executable = True,
        cfg = "target",
    ),
    "_proctor": attr.label(
        default = "//test/runtimes/proctor:proctor_bin",
        executable = True,
        cfg = "target",
    ),
    # Needed to invalidate the bazel cache in case of any code changes.
    "_runsc": attr.label(
        default = "//:release",
        cfg = "target",
    ),
}

_runtime_test = rule(
    implementation = _runtime_test_impl,
    attrs = _runtime_attrs,
    test = True,
)

# The existing public language jobs allow each action 1800 seconds.
_runtime_timeout = transition(
    implementation = lambda _settings, _attr: {"//command_line_option:test_timeout": "1800"},
    inputs = [],
    outputs = ["//command_line_option:test_timeout"],
)

_owned_runtime_test = rule(
    implementation = _runtime_test_impl,
    attrs = _runtime_attrs,
    cfg = _runtime_timeout,
    test = True,
)

def runtime_test(name, archive, partitions, memory = "4GB", **kwargs):
    """Declares the installed runtime label and both Bazel-owned test suites."""
    _runtime_test(
        name = name,
        image = name,  # Resolved as images/runtimes/%s.
        tags = [
            "no-sandbox",
            "manual",
        ] + local_test_tags,
        **kwargs
    )

    for mode in ["directfs", "goferfs"]:
        tests = []
        for partition in range(1, partitions + 1):
            test = "%s_%s_%d" % (name, mode, partition)
            _owned_runtime_test(
                name = test,
                image = name,
                image_archive = archive,
                directfs = mode == "directfs",
                args = [
                    "--partition=%d" % partition,
                    "--total_partitions=%d" % partitions,
                ],
                exec_properties = {
                    "test.EstimatedCPU": "4",
                    "test.EstimatedMemory": memory,
                    "test.EstimatedFreeDiskBytes": "20GB",
                    "test.container-image": "docker://gcr.io/flame-public/rbe-ubuntu22-04@sha256:0d84a80bb0fc36ba5381942adcf6493249594dcc9044845c617b78c9b621cae3",
                    "test.dockerUser": "root",
                    "test.network": "external",
                    "test.network-enable-ipv6": "true",
                    "test.workload-isolation-type": "firecracker",
                    "test.recycle-runner": "false",
                },
                tags = ["manual"],
                target_compatible_with = ["@platforms//cpu:x86_64"],
                **kwargs
            )
            tests.append(test)
        native.test_suite(
            name = name + "_" + mode,
            tests = tests,
            tags = ["manual"],
        )

def exclude_test(name, exclude_file):
    """Test that a exclude file parses correctly."""
    go_test(
        name = name + "_exclude_test",
        library = ":runner",
        srcs = ["exclude_test.go"],
        args = ["--exclude_file", "test/runtimes/" + exclude_file],
        data = [exclude_file],
    )
