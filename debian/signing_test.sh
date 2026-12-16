#!/bin/bash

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
set -euo pipefail

if [[ ${1:-} == --inside ]]; then
  # Fail before the publisher can attempt to install anything.
  dpkg-sig --help >/dev/null
  apt-ftparchive --help >/dev/null
  xz --help >/dev/null

  bash /work/make_test_key.sh /work/fixture.key
  bash /work/make_apt.sh /work/fixture.key qualification /work/repo \
    /work/x86_64/runsc.deb /work/aarch64/runsc.deb

  verify_home=$(mktemp -d)
  export GNUPGHOME="$verify_home"
  gpg --batch --import /work/fixture.key
  gpg --armor --export > /work/fixture-public.asc
  gpgconf --kill all
  rm -rf "$verify_home" /work/fixture.key
  export GNUPGHOME
  GNUPGHOME=$(mktemp -d)
  trap 'gpgconf --kill all; rm -rf "$GNUPGHOME"' EXIT
  gpg --batch --import /work/fixture-public.asc

  release=/work/repo/dists/qualification
  gpg --verify "$release/Release.gpg" "$release/Release"
  gpg --output /work/unsigned-release --decrypt "$release/InRelease"
  cmp "$release/Release" /work/unsigned-release

  for arch in amd64 arm64; do
    index="$release/main/binary-$arch/Packages"
    index_path=${index#"$release/"}
    index_digest=$(awk -v wanted_path="$index_path" '
      /^SHA256:$/ { sha256 = 1; next }
      /^[^[:space:]]/ { sha256 = 0 }
      sha256 && $3 == wanted_path { print $1 }
    ' "$release/Release")
    printf '%s  %s\n' "$index_digest" "$index" | sha256sum --check --strict
    grep -Fx "Architecture: $arch" "$index"
    file=$(awk '$1 == "Filename:" { print $2 }' "$index")
    digest=$(awk '$1 == "SHA256:" { print $2 }' "$index")
    printf '%s  %s\n' "$digest" "/work/repo/$file" | sha256sum --check --strict
    dpkg-sig --verify "/work/repo/$file" | grep '^GOODSIG '
  done
  echo 'Verified signatures and indexed hashes for both release packages.'
  exit 0
fi

archive=$1
stage=$(mktemp -d "$TEST_TMPDIR/signing.XXXXXX")
trap 'rm -rf "$stage"' EXIT
cp "$0" "$stage/signing_test.sh"
cp "$2" "$stage/make_test_key.sh"
cp "$3" "$stage/make_apt.sh"
shift 3
for path in "$@"; do
  [[ ${path##*/} == runsc.deb ]] || continue
  directory=${path%/*}
  arch=${directory##*/}
  mkdir "$stage/$arch"
  cp "$path" "$stage/$arch/runsc.deb"
done
test -s "$stage/x86_64/runsc.deb"
test -s "$stage/aarch64/runsc.deb"

chown -R 65534:65534 "$stage"
docker load -i "$archive"
docker run --rm --network=none --user 65534:65534 \
  --mount "type=bind,source=$stage,target=/work" \
  gvisor.dev/images/release-tools:qualification /work/signing_test.sh --inside
test "$(stat -c %u "$stage/repo/dists/qualification/InRelease")" -eq 65534
