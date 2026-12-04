# Copyright 2026 The gVisor Authors.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Provide the added source files for the license header test."""

def _checks_header(name):
    return (
        not name.startswith(("external/", "images/", "tools/bazeldefs/")) and
        (name.split("/")[-1] == "Makefile" or
         name.endswith((".c", ".cc", ".go", ".h", ".mk", ".proto", ".py", ".s", ".S", ".sh")))
    )

def _license_header_sources(ctx):
    base = ctx.getenv("GVISOR_HEADER_BASE", "")
    head = ctx.getenv("GVISOR_HEADER_HEAD", "")
    files = []
    names = []
    if base or head:
        for commit in [base, head]:
            if len(commit) != 40 or any([c not in "0123456789abcdef" for c in commit.elems()]):
                fail("Set GVISOR_HEADER_BASE and GVISOR_HEADER_HEAD to full commit IDs")
        git = ctx.which("git")
        if git == None:
            fail("Git is required to select added source files")
        root = ctx.path(ctx.attr._module).dirname

        # Detect renames across the whole tree before filtering file types or
        # directories. A rename into scope is still a rename.
        result = ctx.execute([
            git,
            "-C",
            str(root),
            "diff",
            "--name-only",
            "--diff-filter=A",
            "--find-renames=50%",
            "-z",
            base + "..." + head,
            "--",
        ])
        if result.return_code:
            fail("Cannot select added source files: " + result.stderr)

        for name in result.stdout.split("\000")[:-1]:
            if not _checks_header(name):
                continue
            source = root.get_child(name)
            ctx.watch(source)
            if not source.exists or source.is_dir:
                continue
            if not str(source.realpath).startswith(str(root.realpath) + "/"):
                fail("Source resolves outside the checkout: " + name)

            # Numeric paths avoid Bazel label restrictions on Git filenames.
            path = "sources/" + str(len(names))
            ctx.symlink(source, path)
            names.append(name)
            files.append(path)

    # An empty manifest denotes an unconfigured comparison. A configured
    # comparison can legitimately have no files.
    ctx.file("manifest", "\000".join(["configured"] + names) + "\000" if base else "")
    ctx.file("BUILD.bazel", "\n".join([
        'exports_files(["manifest"])',
        'filegroup(name = "files", srcs = %s, visibility = ["//visibility:public"])' % repr(files),
    ]))

license_header_sources = repository_rule(
    implementation = _license_header_sources,
    attrs = {"_module": attr.label(default = "//:MODULE.bazel")},
    local = True,
)
