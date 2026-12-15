"""Run the locking tests with the runtime lock-order checker."""

load("@with_cfg.bzl", "with_cfg")
load("//tools:defs.bzl", "go_test")

_lockdep_flag = Label("//tools:enable_lockdep")

# with_cfg instantiates the internal rules through the generated macros.
# buildifier: disable=unused-variable
_lockdep_go_test, _lockdep_go_test_internal = with_cfg(go_test).set(_lockdep_flag, True).build()

# buildifier: disable=unused-variable
_no_lockdep_go_test, _no_lockdep_go_test_internal = with_cfg(go_test).set(_lockdep_flag, False).build()

def locking_test_matrix(name, **kwargs):
    """Run the same fixtures with and without the runtime checker.

    Args:
        name: Base name for the test and its variants.
        **kwargs: Arguments passed to each go_test.
    """
    go_test(name = name, **kwargs)
    _lockdep_go_test(name = name + "_lockdep", nogo = False, tags = ["manual"], **kwargs)
    _no_lockdep_go_test(name = name + "_no_lockdep", nogo = False, tags = ["manual"], **kwargs)
    native.test_suite(
        name = name + "_matrix",
        tags = ["manual"],
        tests = [
            ":" + name + "_lockdep",
            ":" + name + "_no_lockdep",
        ],
    )
