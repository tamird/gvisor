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

runsc="${RUNSC_DO_BINARY:-$TEST_SRCDIR/$TEST_WORKSPACE/release/runsc}"
for variant in "$@"; do
  printf '%s: UID %d\n' "$variant" "$EUID"
  if [[ -n ${TEST_WORKSPACE:-} && $variant != root && $EUID == 0 ]]; then
    echo "The rootless smoke test must start as an unprivileged user" >&2
    exit 1
  fi
  case "$variant" in
    rootless)
      "$runsc" --rootless do true
      ;;
    rootless_network_none)
      "$runsc" --rootless --network=none do true
      ;;
    root)
      if [[ ${RUNSC_DO_PRIVATE_ROUTE:-} != 1 ]]; then
        # Keep the privileged process from inheriting Bazel's test log.
        sudo "$runsc" do true 2>&1 | cat
        continue
      fi
      # A Firecracker guest with external networking disabled has no default
      # route. Supply one on a private link to exercise runsc's setup and cleanup.
      export PATH="/usr/sbin:/sbin:$PATH"
      unshare --mount --net -- bash -euc '
        ip link add smoke0 type veth peer name smoke1
        ip addr add 192.0.2.2/24 dev smoke0
        ip link set dev smoke0 up
        ip link set dev smoke1 up
        ip route add default via 192.0.2.1 dev smoke0
        routes=$("$1" --alsologtostderr do ip -4 route show default)
        if [[ $routes != *"default via "* || $routes == *"via 192.0.2.1 "* ]]; then
          printf "Expected a guest default gateway, got %s\n" "$routes" >&2
          exit 1
        fi
        netns=$(ip netns list)
        nat_rules=$(iptables -t nat -S)
        if [[ -n $netns || $nat_rules == *runsc-* ]]; then
          echo "runsc do left a named namespace or NAT rule" >&2
          exit 1
        fi
      ' runsc-do "$runsc"
      ;;
    *)
      printf 'Unknown runsc do smoke test: %s\n' "$variant" >&2
      exit 2
      ;;
  esac
done
