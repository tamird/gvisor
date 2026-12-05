set -euo pipefail
bazel cquery --config="${QUAL_CONFIG}" --extra_toolchains=@llvm//toolchain:all --output=files @llvm//tools:clang-tidy > "${RESULT_DIR}/companion-tidy-path.txt"
grep -E 'llvm_toolchain_minimal.*/bin/clang-tidy$' "${RESULT_DIR}/companion-tidy-path.txt"
bazel build --config="${QUAL_CONFIG}" --extra_toolchains=@llvm//toolchain:all --jobs=50 @llvm//tools:clang-tidy
execroot="$(bazel info --config="${QUAL_CONFIG}" execution_root)"
companion_link="${execroot}/$(cat "${RESULT_DIR}/companion-tidy-path.txt")"
companion="$(realpath "$(dirname "$companion_link")")/clang-tidy"
test -x "$companion"
"$companion" --version
printf '%s\n' "$companion" > "${RESULT_DIR}/stable-companion-path.txt"
python3 tools/gen_compile_commands.py --bazel-options="--config=${QUAL_CONFIG} --extra_toolchains=@llvm//toolchain:all --jobs=50" //test/util:fuse_util
cp compile_commands.json "${RESULT_DIR}/compile_commands.json"
python3 - <<'CHECK'
import json,pathlib,os
p=pathlib.Path(os.environ['RESULT_DIR']);db=json.loads(pathlib.Path('compile_commands.json').read_text());es=[e for e in db if e['file'].endswith('/test/util/fuse_util.cc')];assert len(es)==1;e=es[0];a=e['arguments'];includes=[pathlib.Path(e['directory'])/a[i+1] for i,x in enumerate(a[:-1]) if x in ('-I','-isystem','-iquote')];hits=[str(d/'linux/fuse.h') for d in includes if (d/'linux/fuse.h').is_file()];assert hits,includes
(p/'header-admission.json').write_text(json.dumps({'source':e['file'],'execroot':e['directory'],'linux_fuse_header':hits},indent=2)+'\n');print(hits)
CHECK
set +e
"${companion}" -p "$PWD" --config-file="$PWD/.clang-tidy" --quiet --warnings-as-errors='*' --export-fixes="${RESULT_DIR}/tidy23-fixes.yaml" "$PWD/test/util/fuse_util.cc" > "${RESULT_DIR}/tidy23.txt" 2>&1
status=$?
set -e
printf '{"tidy23_status":%s}\n' "$status" > "${RESULT_DIR}/diagnostic-status.json"
cat "${RESULT_DIR}/diagnostic-status.json" "${RESULT_DIR}/tidy23.txt"
