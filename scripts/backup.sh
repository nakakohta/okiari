#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
[[ $# == 2 && $1 == /* && $2 == /* ]] || { echo "Usage: $0 /private/backup.pgdump.age /private/age-recipients"; exit 2; }
[[ ! -e $1 && ! -L $1 && -r $2 ]] || { echo 'Target exists or recipients are unreadable' >&2; exit 2; }
command -v age >/dev/null
compose=(docker compose --project-name "${COMPOSE_PROJECT_NAME:-okiari}" --env-file "${OKIARI_ENV_FILE:-.env}" -f docker-compose.prod.yml)
tmp=$(mktemp -- "${1}.XXXXXX")
trap 'rm -f -- "$tmp"' EXIT
"${compose[@]}" exec -T db pg_dump -U okiari_owner -d okiari --format=custom |
    age --recipients-file "$2" --output "$tmp"
ln -- "$tmp" "$1"
printf 'Encrypted backup created. Verify by restoring to a separate database.\n'
