package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

test_suite(
    name = "lockdep_syscalls",
    tags = ["manual"],
    tests = [
        "//test/rtnetlink:lockdep",
        "//test/rtnetlink/linux:tcp_serv_nogo",
        "//test/syscalls:lockdep",
    ],
)

# These binaries were built by the syscall package wildcard but have no
# runner in the lockdep suite.
filegroup(
    name = "lockdep_syscall_binaries",
    testonly = True,
    srcs = [
        "//test/syscalls/linux:ping_socket_test",
        "//test/syscalls/linux:sigaltstack_test",
        "//test/syscalls/linux:socket_inet_loopback_nogotsan_test",
        "//test/syscalls/linux:socket_ipv4_udp_unbound_loopback_nogotsan_test",
        "//test/syscalls/linux:vfio_pci_device_test",
    ],
    tags = ["manual"],
)
