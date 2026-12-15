"""Bazel's declared release label and the corresponding Debian version."""

_DIGITS = "0123456789"
_LABEL_CHARS = _DIGITS + "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ._+-"

def _release_label_impl(ctx):
    label = ctx.build_setting_value
    digits = [i for i in range(len(label)) if label[i] in _DIGITS]
    if not digits or label == "0.0.0" or label.endswith("-") or any([c not in _LABEL_CHARS for c in label.elems()]):
        fail("set --//tools/bazeldefs:release_label to a release label containing a digit")

    version = ctx.actions.declare_file("release-version.txt")
    ctx.actions.write(version, label[digits[0]:] + "\n")
    return [
        DefaultInfo(files = depset([version])),
        platform_common.TemplateVariableInfo({"GVISOR_RELEASE_LABEL": label}),
    ]

release_label = rule(
    implementation = _release_label_impl,
    build_setting = config.string(flag = True),
)

_DECLARED_RELEASE = "//tools/bazeldefs:declared_release_build"
_VERSION_VAR = "gvisor.dev/gvisor/runsc/version.version"

RELEASE_VERSION_TOOLCHAINS = select({
    _DECLARED_RELEASE: ["//tools/bazeldefs:release_label"],
    "//conditions:default": [],
})

# rules_go expands Make variables in x_defs before linking. Braced values
# instead consume Bazel workspace status, including its host and user.
RELEASE_VERSION_X_DEFS = select({
    _DECLARED_RELEASE: {_VERSION_VAR: "$(GVISOR_RELEASE_LABEL)"},
    "//conditions:default": {_VERSION_VAR: "{STABLE_VERSION}"},
})
