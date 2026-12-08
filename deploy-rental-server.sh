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
export OKIARI_IMAGE_TAG=$2
compose=(docker compose --project-name "${COMPOSE_PROJECT_NAME:-okiari}" --env-file "${OKIARI_ENV_FILE:-.env}" -f docker-compose.prod.yml)
"${compose[@]}" config --quiet
failed() {
    echo 'Deployment failed. Check service logs and the documented rollback decision before retrying.' >&2
    "${compose[@]}" ps >&2 || true
}
trap failed ERR

# A build failure exits here while running containers keep serving.
"${compose[@]}" build db migrate frontend
"${compose[@]}" up -d --wait db
"${compose[@]}" run --rm --no-deps migrate
"${compose[@]}" up -d --wait --wait-timeout 90 --no-build backend frontend
upstream=$("${compose[@]}" port frontend 8080)
[[ $upstream =~ ^127\.0\.0\.1:[0-9]+$ ]]
curl --fail --silent --show-error --retry 5 --max-time 5 "http://$upstream/api/ready"
printf '\nGit revision %s\n' "$2"
docker image inspect --format '{{.Id}} {{index .RepoTags 0}}' "okiari-backend-pg:$2" "okiari-frontend-pg:$2"
