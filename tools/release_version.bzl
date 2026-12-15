# Copyright 2026 The gVisor Authors.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Bazel's declared release label and the corresponding Debian version."""

_DIGITS = "0123456789"
_LABEL_CHARS = _DIGITS + "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ._+-"

def _release_label_impl(ctx):
    label = ctx.build_setting_value
    digits = [i for i in range(len(label)) if label[i] in _DIGITS]
    if not digits or label == "0.0.0" or any([c not in _LABEL_CHARS for c in label.elems()]):
        fail("set --//tools/bazeldefs:release_label to a release label containing a digit")

    debian_version = label[digits[0]:]
    if "_" in debian_version or debian_version.endswith("-"):
        fail("release label %r produces an invalid Debian version" % label)

    version = ctx.actions.declare_file("release-version.txt")
    ctx.actions.write(version, debian_version + "\n")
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
