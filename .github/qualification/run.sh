#!/bin/bash
set -euo pipefail

test "${GITHUB_REPOSITORY:-}" = tamird/gvisor
test "${QUAL_ARCH:-}" = amd64
supplier=1c60760e5e536fc3cef39f076c20e4e0f6bd4b3d
work="$RUNNER_TEMP/qualification"
src="$work/buildbuddy"
git init --quiet "$src"
git -C "$src" remote add origin https://github.com/tamird/buildbuddy.git
git -C "$src" fetch --no-tags --depth=2 origin "$supplier"
git -C "$src" checkout --quiet --detach FETCH_HEAD
test "$(git -C "$src" rev-parse HEAD)" = "$supplier"
version=$(cat "$src/.bazelversion")
test "$version" = 9.3.3
bazel="$work/buildbuddy-bazel"
curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 \
  "https://releases.bazel.build/$version/release/bazel-$version-linux-x86_64" -o "$bazel"
printf '%s  %s\n' 24f30faa845410547a4fdeaa8d083e2eb9e95438b996ca76a0102ff8ef171334 "$bazel" | sha256sum -c -
chmod 700 "$bazel"


(
  cd "$src"
  target=//enterprise/server/cmd/executor:executor_linux_amd64_static
  flags=(--config=release --bes_backend=)
  "$bazel" build "${flags[@]}" --build_event_json_file="$RESULT_DIR/executor-events.json" "$target"
  files=$("$bazel" cquery "${flags[@]}" --output=files "$target")
  mapfile -t outputs <<<"$files"
  test "${#outputs[@]}" -eq 1
  test -x "${outputs[0]}"
  file "${outputs[0]}" | tee "$RESULT_DIR/executor-file.txt"
  readelf -h -l "${outputs[0]}" >"$RESULT_DIR/executor-elf.txt"
  grep -F 'Advanced Micro Devices X86-64' "$RESULT_DIR/executor-elf.txt"
  ! grep -qw INTERP "$RESULT_DIR/executor-elf.txt"
  install -m 0755 "${outputs[0]}" "$RESULT_DIR/executor.bin"
  printf '%s\n' "$supplier" >"$RESULT_DIR/executor-source.txt"
  (cd "$RESULT_DIR" && sha256sum executor.bin >executor.sha256)
)
