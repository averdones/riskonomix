#!/bin/sh
set -eu
# Docker-created bind mounts start as root on Linux. Initialize an empty mount,
# then drop privileges. Existing populated folders keep their ownership.
if [ "$(id -u)" = 0 ]; then
    data_dir=${RISKONOMIX_DATA_DIR:-/data}
    mkdir -p "$data_dir"
    if [ -z "$(ls -A "$data_dir")" ]; then
        chown "${RISKONOMIX_UID:-1000}:${RISKONOMIX_GID:-1000}" "$data_dir"
    fi
    exec setpriv --reuid="${RISKONOMIX_UID:-1000}" --regid="${RISKONOMIX_GID:-1000}" --clear-groups python -m riskonomix.cli "$@"
fi
exec python -m riskonomix.cli "$@"
