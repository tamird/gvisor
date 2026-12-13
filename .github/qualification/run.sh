#!/usr/bin/env bash
set -euo pipefail
docker info --format "{{.ServerVersion}}"
make nogo-tests
