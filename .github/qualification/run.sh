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
    for id in rootless; do
      sudo "$runtime" --root "$probe/state" delete --force "$id" 2>/dev/null || true
    done
  fi
  if [[ -n $docker_id ]]; then
    docker rm -f "$docker_id" >/dev/null
  fi
  sudo rm -rf -- "$probe"
}
trap cleanup EXIT

test "$(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns)" = 1
docker run --rm "$image" /bin/busybox true
sudo grep -Fx "$profile (enforce)" /sys/kernel/security/apparmor/profiles

runtime="$probe/crun"
curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 \
  https://github.com/containers/crun/releases/download/1.31/crun-1.31-linux-amd64 -o "$runtime"
printf '%s  %s\n' 8cacae171bb0e5f9e275adac2eeb2c6ec8c69fdedff7b008eadd8cdd25b0d349 "$runtime" | sha256sum -c -
chmod 700 "$runtime"
"$runtime" features | jq -e '.linux.apparmor.enabled == true'

bazel build --config=x86_64 --build_event_json_file="$RESULT_DIR/rootless-build-events.json" //:release
docker_id=$(docker create "$image")
docker export "$docker_id" | tar --no-same-owner -xf - -C "$bundle/rootfs"
mkdir -p "$bundle/rootfs/opt/gvisor"
cp -aL bazel-bin/release/. "$bundle/rootfs/opt/gvisor/"
"$runtime" spec --bundle "$bundle"
jq --arg profile "$profile" '.process |= (.terminal = false | .apparmorProfile = $profile |
  .args = ["/opt/gvisor/runsc", "--rootless", "--platform=systrap", "--network=none", "--ignore-cgroups",
           "--root=/tmp/gvisor-root", "do", "/bin/true"])' "$bundle/config.json" > "$probe/config.json"
mv "$probe/config.json" "$bundle/config.json"

since=$(date --iso-8601=seconds)
set +e
sudo timeout 90s "$runtime" --root "$probe/state" run --bundle "$bundle" rootless 2>&1 | tee "$RESULT_DIR/rootless.log"
status=${PIPESTATUS[0]}
set -e
sudo journalctl -k --since "$since" --grep 'apparmor="DENIED"' --no-pager > "$RESULT_DIR/apparmor-denials.log" || true
printf '%s\n' "$status" > "$RESULT_DIR/rootless-exit-code.txt"
exit "$status"
