"""Build configuration for the wrk2 benchmark client."""

load("@with_cfg.bzl//:with_cfg.bzl", "with_cfg")

optimized_client, _optimized_client_transition = with_cfg(native.filegroup).set(
    "compilation_mode",
    "opt",
).build()
