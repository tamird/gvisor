#!/usr/bin/env bash
set -euo pipefail

bazel_path="$(command -v bazel)"
test_name=NetlinkRouteTest.IPv4MappedPeerHasNoScopeID
build_options=(--config=x86_64 --spawn_strategy=local
               --strategy=GoStandardLibraryAnalysis=sandboxed --nostamp)
result=0

# Expose only the declared stdlib source inputs to the legacy analyzer.
trap 'git restore --worktree -- tools/nogo/defs.bzl' EXIT
python3 - <<'OVERLAY'
from pathlib import Path
path = Path("tools/nogo/defs.bzl")
text = path.read_text()
start = text.index("def _nogo_stdlib_impl(")
end = text.index("nogo_stdlib = go_rule(", start)
action = text[start:end]
setting = '        execution_requirements = {"no-sandbox": "1"},\n'
assert action.count(setting) == 1
path.write_text(text[:start] + action.replace(setting, "") + text[end:])
OVERLAY
git diff -- tools/nogo/defs.bzl

if ! sudo "$bazel_path" test "${build_options[@]}" --test_strategy=standalone \
  --test_output=all --nocache_test_results "--test_env=GTEST_FILTER=$test_name" \
  //test/syscalls:socket_netlink_route_test_runsc_systrap_directfs \
  2>&1 | tee "$RESULT_DIR/gvisor-peer-scope.log"; then
  result=1
elif ! grep -F "[       OK ] $test_name" "$RESULT_DIR/gvisor-peer-scope.log"; then
  result=1
fi

if ! sudo "$bazel_path" test "${build_options[@]}" //pkg/tcpip:tcpip_test \
  2>&1 | tee "$RESULT_DIR/tcpip-test.log"; then
  result=1
fi

if ! sudo "$bazel_path" build "${build_options[@]}" \
  //test/iptables:iptables_test //test/iptables:iptables_nft_test \
  //test/nftables:nftables_test 2>&1 | tee "$RESULT_DIR/netfilter-build.log"; then
  result=1
fi
exit "$result"
