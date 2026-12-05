set -euo pipefail
python3 tools/gen_compile_commands.py --bazel-options="--config=${QUAL_CONFIG} --extra_toolchains=@llvm//toolchain:all --jobs=50"
cp compile_commands.json "${RESULT_DIR}/compile_commands.json"
set +e
tools/lint.sh --bazel-options="--config=${QUAL_CONFIG} --extra_toolchains=@llvm//toolchain:all --jobs=50" clang-tidy
canonical_status=$?
checker="${LINT_CACHE_DIR:-${HOME}/.cache/gvisor/lint}/clang-tidy-22.1.8/clang_tidy/data/bin/clang-tidy"
"${checker}" --version
python3 "${RUNNER_TEMP}/qualification/plan/.github/qualification/clang_tidy.py" --clang-tidy="${checker}" --config-file="$PWD/.clang-tidy" --database="$PWD/compile_commands.json" --jobs="$(nproc)"
strict_status=$?
set -e
printf '{"canonical_status":%s,"strict_status":%s}\n' "$canonical_status" "$strict_status" > "${RESULT_DIR}/lint-status.json"
test "$canonical_status" -eq 0
test "$strict_status" -eq 0
