"""Run the locking tests with the runtime lock-order checker."""

load("@with_cfg.bzl", "with_cfg")
load("//tools:defs.bzl", "go_test")

_lockdep_go_test, _lockdep_go_test_internal = with_cfg(go_test).set(Label("//tools:enable_lockdep"), True).build()

def locking_test_matrix(name, **kwargs):
    """Run the same fixtures with and without the runtime checker."""
    go_test(name = name, **kwargs)
    _lockdep_go_test(name = name + "_lockdep", **kwargs)
    native.test_suite(
        name = name + "_matrix",
        tests = [
            ":" + name,
            ":" + name + "_lockdep",
        ],
    )
