#!/usr/bin/env bash
set -eu

owner="$(id -u):$(id -g)"
status=0
sudo -n -E unshare --mount --propagation private -- "$@" || status=$?

# Bazel must be able to validate the outputs after the root test exits.
sudo -n chown -Rh -- "$owner" "$TEST_UNDECLARED_OUTPUTS_DIR"
if [[ -e "$XML_OUTPUT_FILE" ]]; then
  sudo -n chown -h -- "$owner" "$XML_OUTPUT_FILE"
fi
exit "$status"
