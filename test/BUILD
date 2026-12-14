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
