#!/bin/bash
set -euo pipefail

export PATH="$BAZEL_INSTALL_DIR:$PATH"
git fetch --depth=3 --no-tags --no-write-fetch-head origin "$SOURCE"
base=$(git rev-parse "$SOURCE~2")
tools/check_license_headers.sh "$base"
grep -Fx 'Checked 2 newly added file(s); all carry the license header.' \
  bazel-testlogs/tools/license_headers_test/test.log
