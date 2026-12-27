#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
command -v docker >/dev/null || { echo "Docker Engine is required" >&2; exit 1; }
docker compose version >/dev/null
python3 configure.py init
docker compose up -d --build
docker compose ps
echo 'Gateway is bound to the Linux host loopback only. See README.zh-CN.md for private remote access.'
