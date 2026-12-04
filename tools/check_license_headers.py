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

"""Check the Apache license headers of newly added source files."""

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
  contents = manifest.read_bytes()
  if not contents:
    sys.exit("Set GVISOR_HEADER_BASE and GVISOR_HEADER_HEAD with --repo_env.")
  names = contents.split(b"\0")[1:-1]

  failed = 0
  for index, name in enumerate(names):
    header = read_header(manifest.parent / "sources" / str(index))
    if re.search(rb"DO NOT EDIT|@generated", header, re.IGNORECASE):
      continue
    if BODY in header and COPYRIGHT.search(header):
      continue
    kind = (
        "invalid"
        if re.search(rb"copyright|licen[cs]e|SPDX", header, re.IGNORECASE)
        else "missing"
    )
    print(f"{os.fsdecode(name)}: {kind} Apache 2.0 license header", file=sys.stderr)
    failed += 1

  if failed:
    print(
        f"Add the standard license header to {failed} newly added file(s).",
        file=sys.stderr,
    )
    return 1

  print(f"Checked {len(names)} newly added file(s); all carry the license header.")
  return 0


if __name__ == "__main__":
  sys.exit(main(Path(sys.argv[1])))
