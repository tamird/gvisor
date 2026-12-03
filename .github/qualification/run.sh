set -euxo pipefail
export DOCKER_BUILD=false
node=nodejs22.2.0
image=runtimes_$node
test "$(make -s local-image-$image)" = gvisor.dev/images/runtimes/nodejs22.2.0:b5dcd55305059316
test "$(make -s list-all-images | grep '^runtimes_nodejs')" = "$image"
status=0
make -qrp RUNTIME_BIN=/bin/true "$node-runtime-tests" > "$RUNNER_TEMP/node-make-db" || status=$?
test "$status" -le 1
grep -Fx "$node-runtime-tests: load-$image /bin/true" "$RUNNER_TEMP/node-make-db"
ctx=images/runtimes/$node
docker buildx build --check --platform linux/amd64 -f "$ctx/Dockerfile.x86_64" "$ctx"
test "$(bazel query 'tests(//test/runtimes:nodejs22.2.0)' --output=label_kind)" = '_runtime_test rule //test/runtimes:nodejs22.2.0'
git diff --check "$BASE" HEAD
