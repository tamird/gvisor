set -euo pipefail

test "$(docker info --format '{{.CgroupVersion}}')" = 2
runtime="gv-ubi10-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
runtime="$runtime-cgroupv2"
image=gvisor.dev/images/ubi10-init:latest
config=/etc/docker/daemon.json
backup="$RUNNER_TEMP/docker-daemon.json"
if sudo test -f "$config"; then
  sudo cp "$config" "$backup"
fi
cleanup() {
  if sudo test -f "$backup"; then
    sudo cp "$backup" "$config"
  else
    sudo rm -f "$config"
  fi
  sudo systemctl reload docker
}
trap cleanup EXIT

flags=(--color=no --curses=no --config=x86_64 --lockfile_mode=off --jobs=4)
bazel build "${flags[@]}" //:release //images:ubi10_init_archive
archive=$(bazel cquery "${flags[@]}" --output=files //images:ubi10_init_archive)
test -f "$archive"
docker load --input "$archive"
test "$(docker image inspect "$image" --format '{{.Architecture}}')" = amd64
sudo "$PWD/bazel-bin/release/runsc" install --config_file="$config" \
  --experimental=true --runtime="$runtime" -- \
  --in-sandbox-cgroup=v2 --allow-suid --TESTONLY-test-name-env=RUNSC_TEST_NAME
sudo systemctl reload docker
docker info --format '{{range $name, $_ := .Runtimes}}{{println $name}}{{end}}' |
  grep -Fx "$runtime"
bazel test "${flags[@]}" --nocache_test_results --test_output=all \
  --test_env="RUNTIME=${runtime%-cgroupv2}" \
  '--test_arg=-test.run=^TestSystemdUBI10Init$' --test_arg=-test.v \
  //test/e2e:integration_runtime_test 2>&1 | tee "$RESULT_DIR/systemd-boot.log"
grep -E '^--- PASS: TestSystemdUBI10Init \(' "$RESULT_DIR/systemd-boot.log"
