"""Compiler tool adapters for the website bundle RBE experiment."""

load("@bazel_tools//tools/cpp:toolchain_utils.bzl", "find_cpp_toolchain")
load("@rules_cc//cc:defs.bzl", "CcInfo")
load("@rules_foreign_cc//foreign_cc/private:cc_toolchain_util.bzl", "absolutize_path_in_str", "get_flags_info", "get_tools_info")
load("@rules_foreign_cc//foreign_cc/private/framework:platform.bzl", "PLATFORM_CONSTRAINTS_RULE_ATTRIBUTES")

def _shell_args(ctx, args):
    return " ".join(['"' + absolutize_path_in_str(ctx.workspace_name, "${EXT_BUILD_ROOT}/", arg).replace('"', '\\"') + '"' for arg in args])

def _impl(ctx):
    toolchain = find_cpp_toolchain(ctx)
    tools = get_tools_info(ctx)
    flags = get_flags_info(ctx)
    runtimes = ([ctx.file._libcxx, ctx.file._libcxxabi] if ctx.attr.cxx else []) + [ctx.file._unwind]
    runtime_paths = [runtime.path for runtime in runtimes]
    compiler = absolutize_path_in_str(ctx.workspace_name, "${EXT_BUILD_ROOT}/", tools.cxx if ctx.attr.cxx else tools.cc, force = True)
    out = ctx.actions.declare_file(ctx.label.name)
    extra_files = []
    extra_inputs = []
    include_flags = []
    link_flags = []
    if ctx.attr.ffi:
        ffi = ctx.attr.ffi[CcInfo]
        [library] = [library for item in ffi.linking_context.linker_inputs.to_list() for library in item.libraries]
        archive = ctx.actions.declare_file("libffi.a")
        ctx.actions.symlink(output = archive, target_file = library.pic_static_library)
        extra_files.extend([archive, library.pic_static_library])
        extra_inputs.append(ffi.compilation_context.headers)
        include_flags.extend(["-I" + path for path in ffi.compilation_context.system_includes.to_list()])
        link_flags.append("-L" + archive.dirname)
        strip = ctx.actions.declare_file("strip")
        strip_path = absolutize_path_in_str(ctx.workspace_name, "${EXT_BUILD_ROOT}/", tools.strip, force = True)
        ctx.actions.write(
            strip,
            "#!/bin/bash\nexport EXT_BUILD_ROOT=\"${{0%/bazel-out/*}}\"\nexec \"{}\" \"$@\"\n".format(strip_path),
            is_executable = True,
        )
        extra_files.append(strip)
    ctx.actions.write(out, """#!/bin/bash
set -eu
export EXT_BUILD_ROOT="${{0%/bazel-out/*}}"
mode=link
args=()
for arg; do
  case "$arg" in
    -Wno-packed-bitfield-compat|-Wsuggest-attribute=format|-Wsuggest-attribute=noreturn) continue ;;
    -std=gnu99) {cxx_standard} ;;
  esac
  args+=("$arg")
done
set -- "${{args[@]}}"
for arg; do
  case "$arg" in
    -c|-E|-S|-M|-MM) mode=compile; break ;;
    -shared) mode=shared ;;
  esac
done
case "$mode" in
  shared) set -- "$@" {shared} ;;
  link) set -- "$@" {link} ;;
esac
exec "{compiler}" {compile} {ffi} "$@"
""".format(
        shared = _shell_args(ctx, flags.cxx_linker_shared + runtime_paths),
        link = _shell_args(ctx, flags.cxx_linker_executable + runtime_paths),
        compiler = compiler,
        cxx_standard = "continue" if ctx.attr.cxx else ":",
        ffi = _shell_args(ctx, include_flags + link_flags),
        compile = _shell_args(ctx, flags.cxx if ctx.attr.cxx else flags.cc),
    ), is_executable = True)
    return [DefaultInfo(executable = out, files = depset([out] + runtimes + extra_files, transitive = [toolchain.all_files] + extra_inputs))]

native_cc = rule(
    implementation = _impl,
    executable = True,
    attrs = {"cxx": attr.bool(), "ffi": attr.label(providers = [CcInfo]), "copts": attr.string_list(), "linkopts": attr.string_list(), "set_file_prefix_map": attr.bool(default = True), "_unwind": attr.label(default = "@llvm//runtimes/libunwind:libunwind.static", allow_single_file = True), "_libcxx": attr.label(default = "@llvm//runtimes/libcxx:libcxx.static", allow_single_file = True), "_libcxxabi": attr.label(default = "@llvm//runtimes/libcxx:libcxxabi.static", allow_single_file = True)} | PLATFORM_CONSTRAINTS_RULE_ATTRIBUTES,
    fragments = ["cpp"],
    toolchains = ["@bazel_tools//tools/cpp:toolchain_type"],
)
