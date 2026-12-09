#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
[[ $# == 3 && $1 == /* && $2 == /* && $3 =~ ^okiari_restore_[a-z0-9_]+$ && ${#3} -le 63 ]] || {
    echo "Usage: $0 /private/backup.pgdump.age /private/age-identity okiari_restore_NAME"; exit 2;
}
command -v age >/dev/null
: "${COMPOSE_PROJECT_NAME:?Set an isolated Compose project name for restore}"
: "${OKIARI_SOURCE_PROJECT:?Set the source PostgreSQL Compose project name}"
: "${OKIARI_ENV_FILE:?Set the restore deployment environment file explicitly}"
[[ $COMPOSE_PROJECT_NAME != "$OKIARI_SOURCE_PROJECT" ]] || { echo 'Restore requires a separate Compose project' >&2; exit 2; }
compose=(docker compose --project-name "$COMPOSE_PROJECT_NAME" --env-file "$OKIARI_ENV_FILE" -f docker-compose.prod.yml)
app_containers=$("${compose[@]}" ps --all --quiet backend frontend)
[[ -z $app_containers ]] || { echo 'Use a restore project without application containers' >&2; exit 2; }
target=$("${compose[@]}" ps --status running --quiet db)
[[ -n $target && $target != *$'\n'* ]] || { echo 'Start exactly one restore database container' >&2; exit 2; }
data_volume() {
    docker inspect --format '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}' "$1"
}
volume=$(data_volume "$target")
[[ $volume == "${COMPOSE_PROJECT_NAME}_postgres17_alpine_data" ]] || {
    echo 'Restore database is not using its own Compose data volume' >&2; exit 2;
}
sources=$(docker ps --all --quiet --filter "label=com.docker.compose.project=$OKIARI_SOURCE_PROJECT" \
    --filter 'label=com.docker.compose.service=db')
if [[ -z $sources && ${OKIARI_RESTORE_OFF_HOST:-0} != 1 ]]; then
    echo 'Source container not found. Use off-host restore mode only for a verified backup from a different host.' >&2
    exit 2
fi
for source in $sources; do
    source_volume=$(data_volume "$source")
    [[ $source_volume != "$volume" ]] || { echo 'Source and restore data volumes must differ' >&2; exit 2; }
done
# Authenticate the entire ciphertext before creating the scratch database.
age --decrypt --identity "$2" "$1" >/dev/null
"${compose[@]}" exec -T db createdb -U okiari_owner "$3"
age --decrypt --identity "$2" "$1" |
    "${compose[@]}" exec -T db pg_restore -U okiari_owner --dbname "$3" --single-transaction --exit-on-error --no-privileges
"${compose[@]}" exec -T db psql -X -v ON_ERROR_STOP=1 -U okiari_owner -d "$3" -c "DELETE FROM app_sessions"
printf 'Restored into %s. Reapply runtime grants before isolated smoke tests.\n' "$3"
