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


"""Build and package the native fixtures using Node's release headers."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile


def package_fixtures(output: Path) -> None:
    node = Path(os.environ["NODE"])
    headers = Path(os.environ["NODE_HEADER"]).parents[2]
    node_gyp = node.parents[1] / "lib/node_modules/npm/node_modules/node-gyp/bin/node-gyp.js"
    source = Path.cwd()

    with tempfile.TemporaryDirectory(dir=source) as directory:
        workspace = Path(directory)
        for name in ("deps", "doc", "src", "test", "tools"):
            shutil.copytree(source / name, workspace / name)
        env = os.environ.copy()
        # node-gyp must use the same declared Make as its parent.
        env["MAKE"] = os.environ["NODE_FIXTURE_MAKE"]
        # The Node 26 V8 headers require C++20 even when the selected
        # compiler toolchain defaults to an older dialect.
        env["CXXFLAGS"] = env.get("CXXFLAGS", "") + " -std=gnu++20"
        env["npm_config_offline"] = "true"
        env["npm_config_audit"] = "false"
        env["npm_config_fund"] = "false"
        env["npm_config_cache"] = str(workspace / "npm-cache")
        env["PATH"] = f"{node.parent}:{env['PATH']}"
        npm = node.parents[1] / "lib/node_modules/npm/bin/npm-cli.js"
        archives = [
            Path(os.environ["EXT_BUILD_ROOT"]) / archive
            for archive in os.environ["NODE_NPM_ARCHIVES"].split()
        ]
        subprocess.run([node, npm, "cache", "add", *archives], env=env, check=True)
        for project in ("doc", "eslint"):
            subprocess.run(
                [node, npm, "ci", "--omit=dev"],
                cwd=workspace / "tools" / project,
                env=env,
                check=True,
            )
        subprocess.run(
            [node, "tools/doc/addon-verify.mjs", "--input", "doc/api/addons.md",
             "--output", "test/addons"],
            cwd=workspace,
            env=env,
            check=True,
        )
        for suite in ("addons", "js-native-api", "node-api", "sqlite", "ffi"):
            subprocess.run(
                [sys.executable, "tools/build_addons.py", f"test/{suite}",
                 "--headers-dir", headers, "--out-dir", node.parent,
                 "--node-gyp", node_gyp, "--loglevel", "warn"],
                cwd=workspace,
                env=env,
                check=True,
            )

        with tarfile.open(output, "w", format=tarfile.PAX_FORMAT) as archive:
            for project in ("doc", "eslint"):
                tree = workspace / "tools" / project / "node_modules"
                archive.add(tree, f"node/{tree.relative_to(workspace)}", filter=normalize)
            for suite in ("addons", "js-native-api", "node-api", "sqlite", "ffi"):
                suite_dir = workspace / "test" / suite
                # Generated examples include JS tests and their source files.
                if suite == "addons":
                    for example in sorted(suite_dir.glob("[0-9][0-9]_*")):
                        for path in sorted(example.iterdir()):
                            if path.is_file():
                                archive.add(path, f"node/{path.relative_to(workspace)}", filter=normalize)
                for path in sorted(suite_dir.glob("*/build/Release/*")):
                    if path.is_file():
                        archive.add(path, f"node/{path.relative_to(workspace)}", filter=normalize)


def normalize(member: tarfile.TarInfo) -> tarfile.TarInfo:
    member.uid = member.gid = member.mtime = 0
    member.uname = member.gname = ""
    return member


if __name__ == "__main__":
    package_fixtures(Path(sys.argv[1]))
