"""Repetition and random order of the tests in one process.

A test can leave state or resources behind for the tests that run after it in
the same process. To find this, --config=stress makes each test binary run its
tests more than once in one process, in a random order. Bazel's --runs_per_test
starts a new process for each run, so it cannot find this alone.

Each process selects a random seed and logs it. To run the tests in the same
order again, pass the first seed in the log to --config=stress:

    Go: --test_arg=-test.shuffle=SEED
    GoogleTest: --test_arg=--gtest_random_seed=SEED
    syscall tests in //test/syscalls: --test_arg=--shuffle=SEED

The XML report of a GoogleTest binary describes only the last repetition, so
read the log to find a failure.
"""

_REPEAT = 2

def _select_repeat(args):
    return select({
        "//tools:test_repeat": args,
        "//conditions:default": [],
    })

def go_repeat_args():
    """Returns the arguments that repeat and shuffle the tests of a Go test."""
    return _select_repeat(["-test.count=%d" % _REPEAT, "-test.shuffle=on"])

def gtest_repeat_args():
    """Returns the arguments that repeat and shuffle the tests of a gtest binary."""
    return _select_repeat(["--gtest_repeat=%d" % _REPEAT, "--gtest_shuffle"])

def syscall_repeat_args():
    """Returns the syscall test runner arguments that repeat and shuffle tests."""
    return _select_repeat(["--repeat=%d" % _REPEAT, "--shuffle=on"])
