"""Configuration shared by tests that build a lockdep runtime."""

load("@with_cfg.bzl//:with_cfg.bzl", "with_cfg")

def with_lockdep(kind):
    """Returns a rule builder that enables lockdep for its target graph."""
    return with_cfg(kind).set(Label("//tools:enable_lockdep"), True)

def lockdep_test_pair(kind, lockdep_kind, name, **kwargs):
    """Declares ordinary and lockdep variants with matching test attributes."""
    kind(name = name, **kwargs)
    lockdep_kind(name = name + "_lockdep", **kwargs)
