"""Execution properties for tests requiring physical devices."""

load("@gvisor_device_pools//:pools.bzl", "GPU_POOL", "KVM_POOL")

# The pilot pool exposes /dev/kvm. The test execution group requests it
# without routing the runner or syscall test compilation to that pool.
# https://www.buildbuddy.io/docs/rbe-platforms/#target-level-execution-properties
KVM_TEST_EXEC_PROPERTIES = {
    "test.Pool": KVM_POOL,
    "test.dockerUser": "root",
    "test.network": "off",
    "test.use-self-hosted-executors": "true",
    "test.workload-isolation-type": "oci",
}

GPU_TEST_EXEC_PROPERTIES = KVM_TEST_EXEC_PROPERTIES | {"test.Pool": GPU_POOL}
