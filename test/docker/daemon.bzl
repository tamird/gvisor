"""Declare the image archives and runtime for a private Docker test daemon."""

def _daemon_config_impl(ctx):
    runtime = ctx.executable.runtime
    if runtime == None and ctx.attr.runtime_args:
        fail("runtime arguments require a declared runsc binary")
    output = ctx.actions.declare_file(ctx.label.name + ".json")
    ctx.actions.write(output, json.encode({
        "runsc": runtime.short_path if runtime != None else "",
        "native": runtime == None,
        "images": [archive.short_path for archive in ctx.files.images],
        "runtime_args": ctx.attr.runtime_args,
        "ipv6": ctx.attr.ipv6,
    }))
    runfiles = ctx.runfiles(files = ctx.files.images)
    if runtime != None:
        runfiles = runfiles.merge(ctx.runfiles(files = [runtime]))
        runfiles = runfiles.merge(ctx.attr.runtime[DefaultInfo].default_runfiles)
    return [DefaultInfo(files = depset([output]), runfiles = runfiles)]

_docker_daemon_config = rule(
    implementation = _daemon_config_impl,
    doc = "Declares the release, image archives and runtime arguments for an owned Docker daemon.",
    attrs = {
        "runtime": attr.label(executable = True, cfg = "target"),
        "images": attr.label_list(allow_files = True),
        "runtime_args": attr.string_list(),
        "ipv6": attr.bool(doc = "Enable the default Docker bridge's IPv6 subnet."),
    },
)

def docker_daemon_config(name, runtime = Label("//:release"), **kwargs):
    """Declares an owned daemon; runtime=None selects native runc only.

    Args:
      name: Configuration target name.
      runtime: Declared runsc binary, or None for a native image-build daemon.
      **kwargs: Image archives, runtime arguments and other rule attributes.
    """
    _docker_daemon_config(name = name, runtime = runtime, **kwargs)
