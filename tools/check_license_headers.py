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

"""Check the Apache license headers of tracked source files."""

import itertools
import os
import re
import sys
from pathlib import Path

BODY = b"""Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at
http://www.apache.org/licenses/LICENSE-2.0
Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License."""

COPYRIGHT = re.compile(
    rb"^Copyright (?:[0-9]{4}(?:-[0-9]{4})? )?The "
    rb"[A-Za-z0-9_.-]+(?: [A-Za-z0-9_.-]+)* Authors\.",
    re.MULTILINE,
)
COMMENT = re.compile(rb"^\s*(?://+|#+|/\*+|\*+/|\*+|;+)\s*")

BSD = b"""Use of this source code is governed by a BSD-style
license that can be found in the LICENSE file or at
https://developers.google.com/open-source/licenses/bsd."""
BSD_PACKAGES = (b"pkg/hostarch/", b"pkg/safecopy/", b"pkg/sentry/time/", b"pkg/sync/")

MIT_MEMCPY = b"pkg/safecopy/memcpy_amd64.s"
MIT = b"""Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:
The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.
THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE."""


def read_header(path: Path) -> bytes:
  with path.open("rb") as source:
    lines = (
        b" ".join(COMMENT.sub(b"", line).split()).replace(
            b"https://www.apache.org", b"http://www.apache.org", 1
        )
        for line in itertools.islice(source, 40)
    )
    return b"\n".join(filter(None, lines))


def main(manifest: Path) -> int:
  names = manifest.read_bytes().split(b"\0")[:-1]

  failed = 0
  for index, name in enumerate(names):
    header = read_header(manifest.parent / "sources" / str(index))
    if re.search(rb"DO NOT EDIT|@generated", header, re.IGNORECASE):
      continue
    if COPYRIGHT.search(header) and (
        BODY in header or (name.startswith(BSD_PACKAGES) and BSD in header)
    ):
      continue
    if (
        name == MIT_MEMCPY
        and MIT in header
        and all(
            owner in header
            for owner in (b"Lucent Technologies Inc.", b"Vita Nuova Holdings Limited", b"The Go Authors.")
        )
    ):
      continue
    kind = (
        "invalid"
        if re.search(rb"copyright|licen[cs]e|SPDX", header, re.IGNORECASE)
        else "missing"
    )
    print(f"{os.fsdecode(name)}: {kind} license header", file=sys.stderr)
    failed += 1

  if failed:
    print(
        f"Add the standard license header to {failed} source file(s).",
        file=sys.stderr,
    )
    return 1

  print(f"Checked license headers in {len(names)} source file(s).")
  return 0


if __name__ == "__main__":
  sys.exit(main(Path(sys.argv[1])))
