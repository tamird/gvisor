"""Runtime arguments for the private Docker daemon."""

RUNTIME_VARIANTS = {
    "": [],
    "-docker": ["--net-raw", "--allow-packet-socket-write"],
    "-fdlimit": ["--fdlimit=2000"],
    "-dcache": ["--fdlimit=2000", "--dcache=100"],
    "-host-uds": ["--host-uds=all"],
    # Match externalUDSSocketPath in test/e2e/uds_proxy_test.go.
    "-net-uds": ["--network-proxy-path=/tmp/gvisor-net-uds/proxy.sock"],
    "-overlay": ["--overlay2=all:self"],
    "-cgroupv2": ["--in-sandbox-cgroup=v2"],
}
