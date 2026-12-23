#!/usr/bin/env python3

# Copyright 2026 The gVisor Authors.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Generates compile_commands.json from Bazel aquery output.

The database refers to files in an output base that only this script uses. For
the default targets, that output base takes about 5 GB of disk space.
"""

import argparse
import json
import os
import pathlib
import shlex
import subprocess
import sys


def _bazel(bazel, options, command, *args):
  """Runs a bazel command with the given options, returning its stdout."""

  return subprocess.run(
      bazel + [command] + options + list(args),
      check=True,
      text=True,
      stdout=subprocess.PIPE,
  ).stdout


def _compile_actions(bazel, options, targets):
  """Returns the C++ compile actions for the targets' dependencies."""

  query = 'mnemonic("CppCompile", deps({}))'.format(" union ".join(targets))
  return json.loads(
      _bazel(
          bazel,
          options,
          "aquery",
          "--output=jsonproto",
          "--noshow_progress",
          query,
      )
  )["actions"]


def main():
  parser = argparse.ArgumentParser(
      description="Generates compile_commands.json for gVisor's C++ code."
  )
  parser.add_argument(
      "--bazel",
      default="bazel",
      help=(
          "Bazel command, including any startup options (default: %(default)s)."
      ),
  )
  parser.add_argument(
      "--bazel-options",
      default="",
      help="Options passed through to Bazel calls.",
  )
  parser.add_argument(
      "--output",
      type=pathlib.Path,
      default=pathlib.Path(__file__).resolve().parent.parent / "compile_commands.json",
      help="Path to the compilation database.",
  )
  parser.add_argument(
      "targets",
      nargs="*",
      default=["//test/...", "//tools/..."],
      help="Bazel targets to index (default: %(default)s).",
  )
  args = parser.parse_args()
  path = args.output.resolve()
  targets = args.targets
  bazel = shlex.split(args.bazel)
  options = shlex.split(args.bazel_options)

  workspace = pathlib.Path(__file__).parent.parent.resolve()
  os.chdir(workspace)

  # clangd reads external repositories from disk, through the execution root. A
  # build removes the repositories that it does not use from the execution root
  # of its output base, so use an output base that has no other builds. It is in
  # the usual output base, so that `bazel clean --expunge` deletes it.
  output_base = _bazel(bazel, options, "info", "output_base").strip()
  bazel += [
      f"--output_base={output_base}/compile_commands",
      # This cache does not put the files of external repositories on disk.
      "--noexperimental_remote_repo_contents_cache",
  ]
  # Bazel deletes unused entries of this cache, which the output base links to.
  options += ["--repo_contents_cache="]
  try:
    _bazel(
        bazel,
        options,
        "build",
        "--aspects=//tools:cc_compile_inputs.bzl%cc_compile_inputs",
        "--output_groups=cc_compile_inputs",
        # Ignore clang-tidy findings. A header that clang-tidy cannot check is
        # still an analysis error: see tools/clang_tidy/clang_tidy.bzl.
        "--norun_validations",
        # Keep bazel-bin and bazel-out on the usual output base.
        "--experimental_convenience_symlinks=ignore",
        *targets,
    )
    execroot = pathlib.Path(
        _bazel(bazel, options, "info", "execution_root").strip()
    )
    actions = _compile_actions(bazel, options, targets)
  finally:
    _bazel(bazel, [], "shutdown")

  database = []
  seen = set()
  for action in actions:
    arguments = action["arguments"]
    if "-c" not in arguments:
      continue
    source = pathlib.Path(arguments[arguments.index("-c") + 1])

    # Skip third-party code.
    if "external" in source.parts:
      continue

    # A source can be compiled by several actions.
    # Skip all but the first.
    if source in seen:
      continue
    seen.add(source)

    # Add the compile command to the database.
    database.append({
        # Special-case for generated files in bazel-out/. When LSP jump is used,
        # it will navigate to the execroot path, so match that in the database.
        "file": str(
            (execroot if source.parts[0] == "bazel-out" else workspace) / source
        ),
        "directory": str(execroot),
        "arguments": arguments,
    })

  with path.open("w") as out:
    json.dump(database, out, indent=4)
  print(f"generated {path}: {len(database)} entries")
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
