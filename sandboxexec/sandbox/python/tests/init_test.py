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

"""Tests for the init program of the gVisor sandbox Python binding."""

import os
import tempfile
import unittest

from gvisor import sandbox


def golden(goarch: str) -> bytes:
  """Returns the init program for goarch that the Go binding's test checks."""
  path = os.path.join(
      os.environ["TEST_SRCDIR"],
      f"_main/sandboxexec/sandbox/testdata/init_{goarch}.hex",
  )
  with open(path) as f:
    return bytes.fromhex(f.read().strip())


class InitTest(unittest.TestCase):

  def test_init_program(self):
    for machine, goarch in [("x86_64", "amd64"), ("aarch64", "arm64")]:
      with self.subTest(machine=machine):
        # pylint: disable-next=protected-access
        self.assertEqual(sandbox._init_program(machine), golden(goarch))
    with self.assertRaises(sandbox.Error):
      # pylint: disable-next=protected-access
      sandbox._init_program("mips")

  def test_write_init_mode(self):
    old_umask = os.umask(0o077)
    try:
      with tempfile.TemporaryDirectory() as temp_dir:
        init_dir = os.path.join(temp_dir, "init")
        # pylint: disable-next=protected-access
        sandbox._write_init(init_dir)
        self.assertEqual(os.stat(init_dir).st_mode & 0o777, 0o755)
        init_path = os.path.join(init_dir, "init")
        self.assertEqual(os.stat(init_path).st_mode & 0o777, 0o555)
    finally:
      os.umask(old_umask)

  def test_write_init_symlink(self):
    with tempfile.TemporaryDirectory() as temp_dir:
      target = os.path.join(temp_dir, "target")
      os.mkdir(target)
      init_dir = os.path.join(temp_dir, "init")
      os.symlink(target, init_dir)
      with self.assertRaises(FileExistsError):
        # pylint: disable-next=protected-access
        sandbox._write_init(init_dir)
      self.assertEqual(os.listdir(target), [])

  def test_mount_hides_init(self):
    for dst in ["/.sandboxexec", "/.sandboxexec/init", ".sandboxexec/x"]:
      with self.subTest(destination=dst):
        with self.assertRaises(ValueError):
          # pylint: disable-next=protected-access
          sandbox._normalize_mounts([sandbox.Mount.tmpfs(dst)])
    for dst in ["/", "/.sandboxexec2"]:
      with self.subTest(destination=dst):
        # pylint: disable-next=protected-access
        sandbox._normalize_mounts([sandbox.Mount.tmpfs(dst)])


if __name__ == "__main__":
  unittest.main()
