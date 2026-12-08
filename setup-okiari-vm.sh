#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")"
[[ $# == 1 ]] || { echo "Usage: $0 <approved-full-commit-sha>" >&2; exit 2; }
docker compose version
printf 'Using the existing Caddy TLS proxy. See docs/deployment.md for new VM configuration.\n'
exec bash ./deploy-rental-server.sh --existing-proxy "$1"
