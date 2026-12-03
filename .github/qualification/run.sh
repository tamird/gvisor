set -euxo pipefail
export DOCKER_BUILD=false

parent=$(make --no-print-directory -s local-image-runtimes_nodejs22.2.0)
overlay=$(make --no-print-directory -s local-image-runtimes_nodejs22.2.0-tests)
test "$parent" = gvisor.dev/images/runtimes/nodejs22.2.0:0ff5c9981b4fd7e7
test "$overlay" = gvisor.dev/images/runtimes/nodejs22.2.0-tests:eea5c29902d00397
status=0
make -qrp RUNTIME_BIN=/bin/true nodejs22.2.0-runtime-tests > "$RUNNER_TEMP/node-make-db" || status=$?
test "$status" -le 1
grep -Fx 'nodejs22.2.0-runtime-tests: nodejs22.2.0-tests-runtime-tests' "$RUNNER_TEMP/node-make-db"
grep -Fx 'nodejs22.2.0-tests-runtime-tests: load-runtimes_nodejs22.2.0-tests /bin/true' "$RUNNER_TEMP/node-make-db"
ctx=images/runtimes/nodejs22.2.0-tests
docker buildx build --check --platform linux/amd64 -f "$ctx/Dockerfile.x86_64" "$ctx"
bazel query 'tests(//test/runtimes:nodejs22.2.0)' --output=label | tee "$RESULT_DIR/node-target.txt"
grep -Fx //test/runtimes:nodejs22.2.0-tests "$RESULT_DIR/node-target.txt"
