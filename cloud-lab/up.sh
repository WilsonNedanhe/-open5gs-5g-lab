#!/bin/sh
# Start only this isolated lab. Exit successfully once its data path works.
set -eu
cd "$(dirname "$0")/.."
docker compose -f cloud-lab/compose.yaml up -d --build
exec python3 -m core_agent.labcheck --prometheus "http://127.0.0.1:${LAB_PROM_PORT:-9090}"
