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

if [[ ${1:-} == --verify ]]; then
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

  release=/work/repo/dists/nightly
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
make_test_key=$2
publisher=$3
export PATH="$(dirname "$(realpath "$4")"):$PATH"
shift 4
stage=$(mktemp -d "$TEST_TMPDIR/signing.XXXXXX")
trap 'rm -rf "$stage"' EXIT
cp "$0" "$stage/signing_test.sh"
cp "$make_test_key" "$stage/make_test_key.sh"
docker load -i "$archive"
docker run --rm --pull=never --network=none \
  --mount "type=bind,source=$stage,target=/work" \
  gvisor.dev/images/release-tools:qualification /work/make_test_key.sh /work/fixture.key

NIGHTLY=true "$publisher" "$archive" "$stage/fixture.key" "$stage/repo" "$@"
docker run --rm --pull=never --network=none \
  --mount "type=bind,source=$stage,target=/work" \
  gvisor.dev/images/release-tools:qualification /work/signing_test.sh --verify
for arch in x86_64 aarch64; do
  (
    cd "$stage/repo/nightly/latest/$arch"
    sha512sum --check --strict gvisor.tar.bz2.sha512 gvisor.tar.zstd.sha512
  )
done
