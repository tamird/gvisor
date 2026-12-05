set -euo pipefail
bazel cquery --config="${QUAL_CONFIG}" --extra_toolchains=@llvm//toolchain:all --aspects=//tools:cc_compile_inputs.bzl%cc_compile_inputs --output_groups=cc_compile_inputs --output=files //test/syscalls/linux:vfio_pci_device_test > "${RESULT_DIR}/compile-inputs.txt"
python3 - <<'CHECK'
import json, os
from pathlib import Path
root = Path(os.environ["RESULT_DIR"])
paths = (root / "compile-inputs.txt").read_text().splitlines()
for suffix in ("/libcxx/libcxx_public_headers", "/libcxx/libcxx_detail_headers", "/libcxxabi/libcxxabi_headers_include_search_directory"):
    assert any(path.endswith(suffix) for path in paths), suffix
for suffix in ("/runtimes/libcxx/libcxx_library_search_directory", "/runtimes/libunwind/libunwind_library_search_directory", "/runtimes/crt_objects_directory_linux", "/runtimes/glibc/glibc_library_search_directory"):
    assert not any(path.endswith(suffix) for path in paths), suffix
(root / "header-preflight.json").write_text(json.dumps({"inputs": len(paths), "three_header_directories": True, "prior_runtime_link_directories_absent": True}, indent=2) + "\n")
CHECK
bazel run --config="${QUAL_CONFIG}" --extra_toolchains=@llvm//toolchain:all @buildifier_prebuilt//:buildifier -- -mode=check "$PWD/tools/cc_compile_inputs.bzl"
python3 tools/gen_compile_commands.py --bazel-options="--config=${QUAL_CONFIG} --extra_toolchains=@llvm//toolchain:all --jobs=50" //test/syscalls/linux:vfio_pci_device_test
cp compile_commands.json "${RESULT_DIR}/compile_commands.json"
tools/lint.sh --bazel-options="--config=${QUAL_CONFIG} --extra_toolchains=@llvm//toolchain:all --jobs=50" clang-format cpplint clang-tidy
checker="${LINT_CACHE_DIR:-${HOME}/.cache/gvisor/lint}/clang-tidy-22.1.8/clang_tidy/data/bin/clang-tidy"
"${checker}" --version
"${checker}" -p "$PWD" --config-file="$PWD/.clang-tidy" --quiet "$PWD/test/syscalls/linux/vfio_pci_device.cc"
printf '%s\n' 'Direct owning clang-tidy completed with exit 0.'
