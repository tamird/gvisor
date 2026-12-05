set -euo pipefail
for mode in native remote; do
  options=(--config="${QUAL_CONFIG}" --extra_toolchains=@llvm//toolchain:all --jobs=50)
  if [[ "$mode" == remote ]]; then options+=(--config=buildbuddy); fi
  bazel cquery "${options[@]}" --aspects=//tools:cc_compile_inputs.bzl%cc_compile_inputs --output_groups=cc_compile_inputs --output=files '//test/... union //tools/...' > "${RESULT_DIR}/${mode}-inputs.txt"
  bazel aquery "${options[@]}" --output=jsonproto --include_artifacts=false --noshow_progress 'mnemonic("CppCompile", deps(//test/... union //tools/...))' > "${RESULT_DIR}/${mode}-actions.json"
done
python3 - <<'CHECK'
import json,os,pathlib,collections
p=pathlib.Path(os.environ['RESULT_DIR']); out={}
for mode in ('native','remote'):
 paths=(p/f'{mode}-inputs.txt').read_text().splitlines()
 for suffix in ('/libcxx/libcxx_public_headers','/libcxx/libcxx_detail_headers','/libcxxabi/libcxxabi_headers_include_search_directory'):
  assert any(v.endswith(suffix) for v in paths), (mode,suffix)
 actions=json.loads((p/f'{mode}-actions.json').read_text())['actions']
 commands=[a['arguments'] for a in actions if '-c' in a.get('arguments',[])]
 own=[a for a in commands if 'external' not in pathlib.PurePosixPath(a[a.index('-c')+1]).parts]
 out[mode]={'inputs':len(paths),'compile_actions':len(commands),'repository_compile_actions':len(own),'repository_sources':len({a[a.index('-c')+1] for a in own}),'compilers':dict(collections.Counter(a[0] for a in own)),'unsupported_flag_actions':sum('-fno-canonical-system-headers' in a or '-fcanonical-system-headers' in a for a in own),'three_header_directories':True}
 assert own and all('clang' in a[0] for a in own),out[mode]
 assert not out[mode]['unsupported_flag_actions'],out[mode]
(p/'preflight-summary.json').write_text(json.dumps(out,indent=2)+'\n'); print(json.dumps(out,indent=2))
CHECK
