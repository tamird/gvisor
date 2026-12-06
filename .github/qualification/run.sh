#!/usr/bin/env bash
set -euo pipefail
test "$(git rev-parse HEAD)" = "$SOURCE"
exec > >(tee "$RESULT_DIR/netem.log") 2>&1
uname -r
if ! command -v tc || ! command -v iperf3 || ! command -v ethtool || ! command -v lsmod; then
  sudo -n apt-get -qq -o Acquire::Retries=1 update
  sudo -n apt-get -qq -o Acquire::Retries=1 install iproute2 iperf3 ethtool kmod
fi
dpkg-query -W iproute2 iperf3 ethtool kmod
sudo -n modprobe sch_netem
timeout 30s sudo -n unshare -m -n -f -p --mount-proc bash -euc '
  ip link add wan0 type veth peer name wan1
  ip link set wan0 up
  ip link set wan1 up
  tc qdisc add dev wan0 root netem delay 5ms loss 5%
  tc -s qdisc show dev wan0
'
