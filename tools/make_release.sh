#!/bin/bash

# Copyright 2018 The gVisor Authors.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#   http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

if [[ "$#" -le 3 ]]; then
  echo "usage: $0 <signing-image-archive> <private-key> <root> <binaries & packages...>"
  echo "The environment variable NIGHTLY may be set to control"
  echo "whether the nightly packages are produced or not."
  exit 1
fi

set -xeo pipefail
signing_archive="$1"
private_key=$(realpath -e "$2")
mkdir -p -- "$3"
root=$(realpath -e "$3")
shift 3

# Select the image by config digest even if another job loads its tag.
config=$(tar -xOf "$signing_archive" manifest.json | jq -er 'if length == 1 then .[0].Config else error("expected one signing image") end')
image_digest=$(tar -xOf "$signing_archive" -- "$config" | sha256sum)
image_id="sha256:${image_digest%% *}"
docker load -i "$signing_archive"
declare -a binaries
declare -a pkgs

# Collect binaries & packages.
for arg in "$@"; do
  if [[ "${arg}" == *.deb ]] || [[ "${arg}" == *.changes ]]; then
    pkgs+=("${arg}")
  else
    binaries+=("${arg}")
  fi
done

export DEBIAN_FRONTEND=noninteractive
# install_raw installs raw artifacts.
#
# Usage: install_raw <dest> [include-python]
#
# Wheels and sdists carry their version in their filename, so unlike the
# architecture-specific tarballs they never overwrite the previous build's
# files. Pass "false" for <include-python> to keep them out of directories that
# are meant to be a fixed-size pointer to the most recent build; otherwise
# those directories grow without bound.
install_raw() {
  local -r dest="$1"
  local -r include_python="${2:-true}"
  local binary arch directory name
  for binary in "${binaries[@]}"; do
    case "$binary" in
      *.whl|*.tar.gz) arch=python ;;
      *)
        # The Bazel archive target groups native archives by architecture.
        directory=${binary%/*}
        arch=${directory##*/}
        case "$arch" in
          x86_64|aarch64) ;;
          *) echo "Unexpected release artifact directory: $binary" >&2; return 1 ;;
        esac
        ;;
    esac
    if [[ "${arch}" == "python" ]] && [[ "${include_python}" != "true" ]]; then
      continue
    fi
    name=$(basename "${binary}")
    mkdir -p "${root}/${dest}/${arch}"
    cp -f "${binary}" "${root}/${dest}/${arch}"
    (cd "${root}/${dest}/${arch}" && sha512sum "${name}" >"${name}.sha512")
  done
}

# install_apt installs an apt repository.
install_apt() {
  local pkg name mount_dir changes
  local -a mounts=() packages=()
  for pkg in "${pkgs[@]}"; do
    [[ "$pkg" == *.deb ]] || continue
    mount_dir="/packages/${#packages[@]}"
    name=${pkg##*/}
    mounts+=(--mount "type=bind,source=$(realpath -e "$pkg"),target=$mount_dir/$name,readonly")
    packages+=("$mount_dir/$name")
    changes="${pkg%.deb}.changes"
    if [[ -f "$changes" ]]; then
      mounts+=(--mount "type=bind,source=$(realpath -e "$changes"),target=$mount_dir/${name%.deb}.changes,readonly")
    fi
  done
  docker run --rm --pull=never --network=none --user "$(id -u):$(id -g)" \
    --mount "type=bind,source=$private_key,target=/private.key,readonly" \
    --mount "type=bind,source=$root,target=/repo" \
    --mount "type=bind,source=$(realpath -e tools/make_apt.sh),target=/make_apt.sh,readonly" \
    "${mounts[@]}" "$image_id" /make_apt.sh /private.key "$1" /repo "${packages[@]}"
}



# If nightly, install only nightly artifacts.
if [[ "${NIGHTLY:-false}" == "true" ]]; then
  # Install the nightly release.
  # https://gvisor.dev/docs/user_guide/install/#nightly
  stamp="$(date -Idate)"
  # Nightly builds are never published to PyPI, so skip the wheels entirely.
  install_raw "nightly/latest" false
  install_raw "nightly/${stamp}" false
  install_apt "nightly"
else
  # Is it a tagged release? Build that.
  tags="$(git tag --points-at HEAD 2>/dev/null || true)"
  if ! [[ -z "${tags}" ]]; then
    # Note that a given commit can match any number of tags. We have to iterate
    # through all possible tags and produce associated artifacts.
    for tag in ${tags}; do
      # LINT.IfChange
      if [[ "$tag" == "buildkite-test-branch" ]]; then
        continue
      fi
      # LINT.ThenChange(../.buildkite/hooks/pre-command)
      # A staging tag names a release that is still being built.
      if [[ "$tag" == release-*-staging ]]; then
        continue
      fi
      name=$(echo "${tag}" | cut -d'-' -f2)
      base=$(echo "${name}" | cut -d'.' -f1)
      # Install the "specific" release. This is the latest release with the
      # given date.
      # https://gvisor.dev/docs/user_guide/install/#specific-release
      install_raw "release/${base}"
      # Install the "point release".
      # https://gvisor.dev/docs/user_guide/install/#point-release
      install_raw "release/${name}"
      tools/make_python_release.sh upload-wheel "${root}/release/${name}/python"
      install_apt "${base}"

      # Install the latest release, unless a newer one exists: a point release
      # for an older date must not move users backwards. The tag itself is not
      # pushed until after the upload, so it is added to the list here.
      # https://gvisor.dev/docs/user_guide/install/#latest-release
      # A separate assignment, so that a failed lookup stops the release.
      published="$(git ls-remote --tags --refs \
        https://github.com/gvisor/gvisor.git 'refs/tags/release-*')"
      newest="$( (echo "${published}" | cut -f2 | sed 's|^refs/tags/||' |
        awk '!/-staging$/'; echo "${tag}") | sort -V | tail -n 1)"
      if [[ "${newest}" != "${tag}" ]]; then
        echo "Not updating the latest release: ${newest} is newer than ${tag}."
        continue
      fi
      # Unlike the versioned directories above, this one is overwritten by every
      # release, so it must not accumulate version-named wheels. PyPI is the
      # canonical source for the latest Python package.
      install_raw "release/latest" false
      install_apt "release"
    done
  else
    # Otherwise, assume it is a raw master commit.
    # https://gvisor.dev/docs/user_guide/install/#head
    # HEAD builds are never published to PyPI, so skip the wheels entirely.
    install_raw "master/latest" false
    install_apt "master"
  fi
fi
