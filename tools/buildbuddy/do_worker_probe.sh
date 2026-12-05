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

id
uname -m
test "$(id -un)" = "$1"
case "$1" in
  nobody)
    unshare --user --map-root-user --mount --net true
    ;;
  root)
    export PATH="/usr/sbin:/sbin:$PATH"
    unshare --mount --net -- bash -euc '
      ip link add smoke0 type veth peer name smoke1
      ip addr add 192.0.2.2/24 dev smoke0
      ip link set dev smoke0 up
      ip link set dev smoke1 up
      ip route add default via 192.0.2.1 dev smoke0
      ip route list default
      ip netns add smoke-probe
      trap "ip netns delete smoke-probe" EXIT
      ip link set smoke1 netns smoke-probe
      iptables -t nat -S
    '
    test -z "$(ip route list default)"
    test -z "$(ip netns list)"
    ;;
esac
