#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
[[ $# == 2 && $1 == /* && $2 == /* ]] || { echo "Usage: $0 /private/backup.pgdump.age /private/age-recipients"; exit 2; }
[[ ! -e $1 && ! -L $1 && -r $2 ]] || { echo 'Target exists or recipients are unreadable' >&2; exit 2; }
command -v age >/dev/null
: "${COMPOSE_PROJECT_NAME:?Set the source PostgreSQL Compose project explicitly}"
: "${OKIARI_ENV_FILE:?Set the source deployment environment file explicitly}"
compose=(docker compose --project-name "$COMPOSE_PROJECT_NAME" --env-file "$OKIARI_ENV_FILE" -f docker-compose.prod.yml)
tmp=$(mktemp -- "${1}.XXXXXX")
trap 'rm -f -- "$tmp"' EXIT
"${compose[@]}" exec -T db pg_dump -U okiari_owner -d okiari --format=custom \
    --exclude-table-data=public.app_sessions --exclude-table-data=public.board_edit_receipts |
    age --recipients-file "$2" --output "$tmp"
ln -- "$tmp" "$1"
printf 'Encrypted backup created. Verify by restoring to a separate database.\n'
