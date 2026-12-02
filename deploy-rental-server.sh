#!/usr/bin/env bash
# Docker Engine と Docker Compose 2.24.4 以降が使える Ubuntu VPS 向けです。
# VPS にデプロイしたい版のソースを配置し、このファイルと同じ場所に .env を用意します。
# 同じ Supabase プロジェクトの VITE_SUPABASE_URL、VITE_SUPABASE_PUBLISHABLE_KEY、
# SUPABASE_URL、SUPABASE_SERVICE_ROLE_KEY を設定し、必要なマイグレーションを適用してください。
#
# 新規に HTTPS で公開する場合は、ドメインの DNS を VPS に向け、TCP 80/443 を開けます。
# 80/443 が空いている状態で、リポジトリ直下から次を実行します。
#   sudo bash deploy-rental-server.sh app.example.com
# Caddy が証明書を取得・更新します。取得後に https://app.example.com/ を開きます。
#
# 既存の HTTPS プロキシを使う場合は、次を実行し、HTTP と WebSocket を
# ホストの http://127.0.0.1:8080 に転送するようにプロキシを設定します。
#   sudo bash deploy-rental-server.sh --existing-proxy
#
# 更新時はソースを更新したあと、初回と同じコマンドを再実行します。
set -euo pipefail

if [[ $# -ne 1 ]]; then
    printf 'Usage: %s DOMAIN | --existing-proxy\n' "${0##*/}" >&2
    exit 2
fi

target=${1,,}
domain_pattern='^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])?$'
if [[ $target != --existing-proxy ]] && { [[ ! $target =~ $domain_pattern ]] || (( ${#target} > 253 )); }; then
    printf 'Enter a public DNS name, for example app.example.com.\n' >&2
    exit 2
fi

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if [[ ! -f .env ]]; then
    printf 'Create .env next to this script and fill in the settings listed above.\n' >&2
    exit 1
fi
chmod 600 .env

# Replace the base port list so older Compose files cannot also publish port 8080 publicly.
compose_override() {
    cat <<'YAML'
services:
  backend:
    environment:
      SUPABASE_URL: ${SUPABASE_URL:?Set SUPABASE_URL in .env}
      SUPABASE_SERVICE_ROLE_KEY: ${SUPABASE_SERVICE_ROLE_KEY:?Set SUPABASE_SERVICE_ROLE_KEY in .env}
  frontend:
YAML

    if [[ $target == --existing-proxy ]]; then
        cat <<'YAML'
    ports: !override
      - "127.0.0.1:8080:80"
YAML
    else
        cat <<'YAML'
    ports: !override []
  caddy:
    image: caddy:2-alpine
    command: ["caddy", "reverse-proxy", "--from", "https://${OKIARI_DEPLOY_DOMAIN}", "--to", "frontend:80"]
    depends_on:
      - frontend
    ports:
      - "80:80"
      - "443:443"
    volumes:
      - caddy_data:/data
      - caddy_config:/config
    restart: unless-stopped
volumes:
  caddy_data:
  caddy_config:
YAML
    fi
}

compose_override | OKIARI_DEPLOY_DOMAIN="$target" docker compose \
    --project-name okiari --env-file .env -f docker-compose.prod.yml -f - up --build -d

if [[ $target == --existing-proxy ]]; then
    printf 'Proxy upstream: http://127.0.0.1:8080\n'
else
    printf 'Public URL: https://%s/ (available after certificate issuance)\n' "$target"
fi
