#!/bin/sh
# Set up a new guest and collect a baseline. This grants no repair authority.
set -eu
cd "$(dirname "$0")/.."
case "${1:-}" in
    n4) LAB_PROM_PORT=19094 ;;
    n6) LAB_PROM_PORT=19096 ;;
    *) echo "Usage: $0 n4|n6 [--assure]" >&2; exit 2 ;;
esac
case "$#:${2:-}" in
    1:) LAB_ASSURANCE=0 ;;
    2:--assure) LAB_ASSURANCE=1 ;;
    *) echo "Usage: $0 n4|n6 [--assure]" >&2; exit 2 ;;
esac
export LAB_ASSURANCE
LAB_CHALLENGE=$1
export LAB_PROM_PORT LAB_CHALLENGE
project="corescope-trial-$LAB_CHALLENGE"
unset DOCKER_HOST DOCKER_CONTEXT DOCKER_TLS DOCKER_TLS_VERIFY DOCKER_CERT_PATH
local_docker() {
    docker --host=unix:///var/run/docker.sock "$@"
}
trial_compose() {
    local_docker compose -p "$project" -f cloud-lab/compose.yaml -f cloud-lab/trials.yaml "$@"
}
# Do not recreate an existing test guest or adopt its subscriber volumes.
existing=$(local_docker ps -aq --filter "label=com.docker.compose.project=$project")
volumes=$(local_docker volume ls -q --filter "label=com.docker.compose.project=$project")
networks=$(local_docker network ls -q --filter "label=com.docker.compose.project=$project")
# Also refuse unlabelled resources with names Compose would otherwise reuse.
named_volumes=$(local_docker volume ls -q --filter "name=^${project}_")
named_networks=$(local_docker network ls -q --filter "name=^${project}_")
if [ -n "$existing$volumes$networks$named_volumes$named_networks" ]; then
    echo "The $project project already exists. Inspect it before starting a fresh trial." >&2
    exit 1
fi
python3 - "$LAB_PROM_PORT" <<'PY'
import socket
import sys

with socket.socket() as sock:
    # Ignore completed connections in TIME_WAIT between back-to-back guests.
    # A live listener still fails this check.
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", int(sys.argv[1])))
    sock.listen(1)
PY
# Reuse the ordinary lab images. Release the one-shot seed container before
# starting QEMU, especially on hosts with the copy-heavy VFS storage driver.
trial_compose up -d --wait --no-build --pull never mongo
trial_compose run --rm --no-deps -T --pull never seed
trial_compose up -d --no-deps --no-build --pull never core prometheus
# The foreground series controller performs its own cancellable readiness wait.
if [ -n "${LAB_TRIAL_OWNER:-}" ]; then exit 0; fi
echo "Collecting seven complete minute readings. No fault has been requested."
exec python3 -m core_agent.trials --check "$LAB_CHALLENGE" --wait 900
