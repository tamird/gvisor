#!/bin/bash
set -euo pipefail

test "${GITHUB_REPOSITORY:-}" = tamird/gvisor
test "${QUAL_ARCH:-}" = amd64
probe=$(mktemp -d "$RUNNER_TEMP/qualification/oci-apparmor.XXXXXX")
bundle="$probe/bundle"
mkdir -p "$bundle/rootfs" "$probe/state"
image=docker.io/library/busybox@sha256:f6a95d611e0a8780fabdb2aec43e31275b2720dfefa3e41b16835bfc42454478
profile=docker-default
docker_id=
runtime=
cleanup() {
  if [[ -n $runtime ]]; then
    for id in fresh reused invalid; do
      sudo "$runtime" --root "$probe/state" delete --force "$id" 2>/dev/null || true
    done
  fi
  if [[ -n $docker_id ]]; then
    docker rm -f "$docker_id" >/dev/null
  fi
  rm -rf -- "$probe"
}
trap cleanup EXIT

docker run --rm "$image" /bin/busybox true
sudo grep -Fx "$profile (enforce)" /sys/kernel/security/apparmor/profiles
docker_id=$(docker create "$image")
docker export "$docker_id" | tar --no-same-owner -xf - -C "$bundle/rootfs"
expected="$profile (enforce)"

for pin in bundled pilot; do
  case "$pin" in
    bundled)
      url=https://storage.googleapis.com/buildbuddy-tools/binaries/crun/crun-1.28-buildbuddy.1_linux-amd64
      sha=0a7befed3ee49dd77022277990abea30600c25432e12fe5f8fba2e6396c5274c
      ;;
    pilot)
      url=https://github.com/containers/crun/releases/download/1.31/crun-1.31-linux-amd64
      sha=8cacae171bb0e5f9e275adac2eeb2c6ec8c69fdedff7b008eadd8cdd25b0d349
      ;;
  esac
  runtime="$probe/$pin"
  curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 "$url" -o "$runtime"
  printf '%s  %s\n' "$sha" "$runtime" | sha256sum -c -
  chmod 700 "$runtime"
  "$runtime" features > "$RESULT_DIR/$pin-features.json"
  jq -e '.linux.apparmor.enabled == true' "$RESULT_DIR/$pin-features.json"
  rm -f -- "$bundle/config.json"
  "$runtime" spec --bundle "$bundle"
  cp "$bundle/config.json" "$probe/base.json"
  jq --arg profile "$profile" '.process |= (.terminal = false | .apparmorProfile = $profile | .args = ["/bin/busybox", "cat", "/proc/self/attr/current"])' "$probe/base.json" > "$bundle/config.json"

  fresh=$(sudo "$runtime" --root "$probe/state" run --bundle "$bundle" fresh | tr -d '\000')
  printf '%s fresh: %s\n' "$pin" "$fresh"
  test "$fresh" = "$expected"

  jq '.process.args = ["/bin/busybox", "sleep", "120"]' "$bundle/config.json" > "$probe/reused.json"
  mv "$probe/reused.json" "$bundle/config.json"
  sudo "$runtime" --root "$probe/state" run --detach --bundle "$bundle" reused
  reused=$(sudo "$runtime" --root "$probe/state" exec --apparmor="$profile" reused /bin/busybox cat /proc/self/attr/current | tr -d '\000')
  printf '%s reused: %s\n' "$pin" "$reused"
  test "$reused" = "$expected"
  sudo "$runtime" --root "$probe/state" delete --force reused

  jq '.process |= (.apparmorProfile = "codex-probe-missing-profile" | .args = ["/bin/busybox", "echo", "unexpected-execution"])' "$bundle/config.json" > "$probe/invalid.json"
  mv "$probe/invalid.json" "$bundle/config.json"
  if sudo "$runtime" --root "$probe/state" run --bundle "$bundle" invalid > "$RESULT_DIR/$pin-invalid.log" 2>&1; then
    echo "The runtime accepted an unknown AppArmor profile" >&2
    exit 1
  fi
  grep -i apparmor "$RESULT_DIR/$pin-invalid.log"
  if grep -Fxq unexpected-execution "$RESULT_DIR/$pin-invalid.log"; then
    exit 1
  fi
  sudo "$runtime" --root "$probe/state" delete --force invalid 2>/dev/null || true
  state=$(sudo "$runtime" --root "$probe/state" list --quiet)
  test -z "$state"
done
