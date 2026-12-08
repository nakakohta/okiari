#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")"
[[ $# == 2 && $1 == --existing-proxy && $2 =~ ^[0-9a-f]{40}$ ]] || {
    echo "Usage: $0 --existing-proxy <approved-full-commit-sha>" >&2; exit 2;
}
[[ $(git rev-parse HEAD) == "$2" && -z $(git status --porcelain) ]] || {
    echo 'Checkout the approved SHA in a clean worktree before deploying.' >&2; exit 2;
}
command -v curl >/dev/null
: "${COMPOSE_PROJECT_NAME:?Set the PostgreSQL Compose project name explicitly}"
: "${OKIARI_ENV_FILE:?Set the PostgreSQL deployment environment file explicitly}"
export OKIARI_IMAGE_TAG=$2
compose=(docker compose --project-name "$COMPOSE_PROJECT_NAME" --env-file "$OKIARI_ENV_FILE" -f docker-compose.prod.yml)
"${compose[@]}" config --quiet
failed() {
    echo 'Deployment failed. Check service logs and the documented rollback decision before retrying.' >&2
    "${compose[@]}" ps >&2 || true
}
trap failed ERR

db_container=$("${compose[@]}" ps --all --quiet db)
if [[ -z $db_container ]]; then
    volumes=$(docker volume ls --quiet)
    if grep -Fxq -- "${COMPOSE_PROJECT_NAME}_postgres17_alpine_data" <<<"$volumes"; then
        echo 'Existing database volume has no container. Recover it with the approved database image first.' >&2
        exit 1
    fi
fi
# Build the application first and keep an existing DB on its current image.
"${compose[@]}" build migrate frontend
if [[ -z $db_container ]]; then
    "${compose[@]}" build db
fi
"${compose[@]}" up -d --wait --wait-timeout 90 --no-build --pull never --no-recreate db
runtime_role=$("${compose[@]}" exec -T db psql -X -At -v ON_ERROR_STOP=1 -U okiari_owner -d okiari \
    -c "SELECT 1 FROM pg_roles WHERE rolname = 'okiari_app'")
if [[ $runtime_role == 1 ]]; then
    # Migration configures the runtime role. Catch an unintended credential change before it can run.
    if ! "${compose[@]}" run --rm --no-deps --pull never backend python -c '
import os
import psycopg
from app.core.postgres import connection_options

try:
    with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=5, **connection_options()) as conn:
        conn.execute("SELECT 1")
except (OSError, psycopg.Error):
    raise SystemExit("Cannot authenticate with the existing runtime database credentials.") from None
'; then
        echo 'Deployment stopped before migration. Check the existing runtime database credential file.' >&2
        exit 1
    fi
fi
"${compose[@]}" run --rm --no-deps --pull never migrate
# Migration has already succeeded. Do not re-run it or re-apply the DB service.
"${compose[@]}" up -d --wait --wait-timeout 90 --no-build --pull never --no-deps backend
"${compose[@]}" up -d --wait --wait-timeout 90 --no-build --pull never --no-deps frontend
upstream=$("${compose[@]}" port frontend 8080)
[[ $upstream =~ ^127\.0\.0\.1:[0-9]+$ ]]
status=$(curl --fail --silent --show-error --noproxy '*' --retry 5 --max-time 5 \
    --output /dev/null --write-out '%{http_code}' "http://$upstream/api/ready")
[[ $status == 200 ]]
printf 'Git revision %s, local readiness HTTP %s\n' "$2" "$status"
for service in backend frontend; do
    tag="okiari-$service-pg:$2"
    container=$("${compose[@]}" ps --quiet "$service")
    running=$(docker inspect --format '{{.Image}}' "$container")
    image=$(docker image inspect --format '{{.Id}}' "$tag")
    [[ $running == "$image" ]] || { echo "Running $service image does not match $tag" >&2; exit 1; }
    printf '%s %s\n' "$running" "$tag"
done
