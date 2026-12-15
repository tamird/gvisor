package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

test_suite(
    name = "lockdep_syscalls",
    tags = ["lockdep"],
    tests = [
        "//test/rtnetlink:lockdep",
        "//test/syscalls:lockdep",
    ],
)
