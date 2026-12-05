set -euo pipefail
make -k DOCKER_BUILD=false lint governance-check
