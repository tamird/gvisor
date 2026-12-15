set -euo pipefail

# Admit a native Docker load before compiling the website.
docker info --format '{{.ServerVersion}}' || exit "$?"
tag="gvisor-qualification/website:$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
if docker image inspect "$tag" >/dev/null 2>&1; then
  echo "Qualification image tag already exists" >&2
  exit 1
fi
container=
cleanup() {
  if [[ -n "$container" ]]; then
    docker rm -f "$container" >/dev/null
  fi
  if docker image inspect "$tag" >/dev/null 2>&1; then
    docker image rm "$tag" >/dev/null
  fi
}
trap cleanup EXIT

timeout 20m make DOCKER_BUILD=false WEBSITE_IMAGE="$tag" \
  WEBSITE_PUBLICATION_TIME=2026-12-15T00:00:00Z \
  BAZEL_OPTIONS='--lockfile_mode=off --jobs=4 --verbose_failures' website-build
docker image inspect "$tag" --format '{{json .Config.Entrypoint}} {{json .Config.ExposedPorts}}' |
  grep -Fx '["/server"] {"8080/tcp":{}}'
container=$(docker run -d --publish 127.0.0.1::8080 "$tag" --custom-domain='*')
address=$(docker port "$container" 8080/tcp)
curl --fail --retry 5 --retry-connrefused --silent --show-error "http://$address/" -o /dev/null
printf '%s\n' "Host Docker loaded the Bazel archive and served the website" >"$RESULT_DIR/website-smoke.txt"
