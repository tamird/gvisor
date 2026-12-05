set -euo pipefail
bazel cquery --config="${QUAL_CONFIG}" --extra_toolchains=@llvm//toolchain:all --aspects=//tools:cc_compile_inputs.bzl%cc_compile_inputs --output_groups=cc_compile_inputs --output=files //test/syscalls/linux:vfio_pci_device_test > "${RESULT_DIR}/compile-inputs.txt"
bazel aquery --config="${QUAL_CONFIG}" --extra_toolchains=@llvm//toolchain:all --output=jsonproto //test/syscalls/linux:vfio_pci_device_test > "${RESULT_DIR}/actions.json"
python3 - <<'CHECK'
import json, os
from pathlib import Path
root = Path(os.environ["RESULT_DIR"])
paths = (root / "compile-inputs.txt").read_text().splitlines()
for suffix in ("/libcxx/libcxx_public_headers", "/libcxx/libcxx_detail_headers", "/libcxxabi/libcxxabi_headers_include_search_directory"):
    assert any(path.endswith(suffix) for path in paths), suffix
actions = json.loads((root / "actions.json").read_text())["actions"]
owning = [a for a in actions if a.get("mnemonic") == "CppCompile" and "test/syscalls/linux/vfio_pci_device.cc" in a.get("arguments", [])]
assert len(owning) == 1
args = owning[0]["arguments"]
assert args[0].endswith("/bin/clang++"), args[0]
assert "-fno-canonical-system-headers" not in args
(root / "preflight.json").write_text(json.dumps({"toolchain_inputs": len(paths), "compiler": args[0], "owning_action": owning[0], "header_closure_present": True}, indent=2) + "\n")
CHECK
