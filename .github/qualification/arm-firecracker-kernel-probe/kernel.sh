#!/bin/sh
set -eu
uname -rm
test "$(uname -m)" = aarch64
