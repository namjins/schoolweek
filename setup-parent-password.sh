#!/bin/sh
set -eu
cd "$(dirname "$0")"
docker compose exec dashboard python /app/server.py --set-parent-password
