#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
[[ $# == 3 && $1 == /* && $2 == /* && $3 =~ ^okiari_restore_[a-z0-9_]+$ ]] || {
    echo "Usage: $0 /private/backup.pgdump.age /private/age-identity okiari_restore_NAME"; exit 2;
}
command -v age >/dev/null
: "${COMPOSE_PROJECT_NAME:?Set an isolated Compose project name for restore}"
: "${OKIARI_SOURCE_PROJECT:?Set the source PostgreSQL Compose project name}"
: "${OKIARI_ENV_FILE:?Set the restore deployment environment file explicitly}"
[[ $COMPOSE_PROJECT_NAME != "$OKIARI_SOURCE_PROJECT" ]] || { echo 'Restore requires a separate Compose project' >&2; exit 2; }
compose=(docker compose --project-name "$COMPOSE_PROJECT_NAME" --env-file "$OKIARI_ENV_FILE" -f docker-compose.prod.yml)
# Authenticate the entire ciphertext before creating the scratch database.
age --decrypt --identity "$2" "$1" >/dev/null
"${compose[@]}" exec -T db createdb -U okiari_owner "$3"
age --decrypt --identity "$2" "$1" |
    "${compose[@]}" exec -T db pg_restore -U okiari_owner --dbname "$3" --single-transaction --exit-on-error --no-privileges
"${compose[@]}" exec -T db psql -X -v ON_ERROR_STOP=1 -U okiari_owner -d "$3" -c "DELETE FROM app_sessions"
printf 'Restored into %s. Reapply runtime grants before isolated smoke tests.\n' "$3"
