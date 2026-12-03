set -euo pipefail
hook=.buildkite/hooks/pre-command
bash -n "$hook"
test ! -e bin
snippet=$(sed -n '/^    archive=bin\/gvisor.tar.bz2$/,/^    sudo tar /p' "$hook")
[[ "$snippet" == *"make copy "* && "$snippet" == *'sudo tar -C /usr/local/bin -xf "$archive"'* ]]
# Start on an empty worker directory, as a fresh Buildkite checkout would.
# The runner is disposable, so exercise the real extraction into /usr/local/bin.
bash -euxo pipefail -c "$snippet"
test -s bin/gvisor.tar.bz2
test ! -e bin/gvisor.tar.zstd
/usr/local/bin/runsc --version
