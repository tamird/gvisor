set -euo pipefail
command -v bazel
python3 tools/gen_compile_commands.py --bazel-options="--config=${QUAL_CONFIG} --extra_toolchains=@llvm//toolchain:all --jobs=50" //test/syscalls/linux:vfio_pci_device_test
tools/lint.sh --bazel-options="--config=${QUAL_CONFIG} --extra_toolchains=@llvm//toolchain:all --jobs=50" clang-tidy
"${LINT_CACHE_DIR:-${HOME}/.cache/gvisor/lint}/clang-tidy-22.1.8/clang_tidy/data/bin/clang-tidy" --version
"${LINT_CACHE_DIR:-${HOME}/.cache/gvisor/lint}/clang-tidy-22.1.8/clang_tidy/data/bin/clang-tidy" -p "$PWD" --config-file="$PWD/.clang-tidy" --quiet "$PWD/test/syscalls/linux/vfio_pci_device.cc"
