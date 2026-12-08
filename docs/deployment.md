# PostgreSQL版のチーム向けデプロイ手順

対象ブランチは `codex/postgresql-selfhosted`。隔離デプロイ用の実行時SHAは `72d0b430f935ffd9bbb169a53f8e619e18593b56`。本番公開は [最終承認条件](#本番公開の最終承認) を満たした後に実施する。手順の実行記録と環境差は [検証報告](test-report.md) を参照する。

## 本番の読み取り専用事前確認

想定は XServer VPS、Ubuntu 24.04 LTS、4 vCPU・4 GB RAM・50 GB NVMe、Docker EngineとCompose v2プラグイン、既存Caddy、公開IPによるHTTPS/WSS。担当者は、Docker権限、GitHub読取権限、Bash、Git、curl、OpenSSL、ACL用の `setfacl`、暗号化バックアップ用のageを準備する。Ubuntu上でのDocker導入やファイアウォール変更はVPS担当者が行う。 [DockerのUbuntu向け手順](https://docs.docker.com/engine/install/ubuntu/)

```sh
uname -sr
free -h
df -h /
docker version
docker compose version
docker compose ls
docker ps --format '{{.Names}} {{.Image}} {{.Ports}}'
docker network ls
docker volume ls
sudo ss -lntup
sudo ufw status verbose
```

- 旧Supabase版、既存Caddy、現在の80/443、Compose名、Dockerネットワークのレンジ、Volume、証明書の保存場所とメモリ・ディスク消費を記録する。併存の余力を判定できない場合は別の検証VMを使う。
- 既存Caddyの `caddy version`、`caddy build-info`、`caddy adapt` と実コンテナのイメージIDを採取し、公開経路、追加モジュール、管理API、証明書、転送ヘッダーを照合する。`caddy adapt` は読み取り対象の設定ファイルを明示する。実際のロード済み構成の出所も確認する。
- ループバック公開の隔離環境は、`127.0.0.1` 抑止の既知の挙動が修正されたDocker Engine 28以降で確認する。SSH/UFW、API・DBの非公開、外部から候補ポートに到達できないことはVPS担当者が確認する。 [Dockerのループバック公開仕様](https://docs.docker.com/engine/network/port-publishing/)

## ソースと隔離環境の設定

```sh
git clone --branch codex/postgresql-selfhosted https://github.com/nakakohta/okiari.git okiari-pg
cd okiari-pg
export OKIARI_DEPLOY_SHA=72d0b430f935ffd9bbb169a53f8e619e18593b56
git switch --detach "$OKIARI_DEPLOY_SHA"
git status --short

export COMPOSE_PROJECT_NAME=okiari-pg-stage
export OKIARI_STAGE_DIR=/srv/okiari/pg-stage
sudo install -d -m 0700 -o "$(id -u)" -g "$(id -g)" "$OKIARI_STAGE_DIR"
export OKIARI_ENV_FILE="$OKIARI_STAGE_DIR/compose.env"
(
    set -e
    set -o noclobber
    umask 077
    openssl rand -hex 32 > "$OKIARI_STAGE_DIR/db-owner"
    openssl rand -hex 32 > "$OKIARI_STAGE_DIR/db-app"
    cat > "$OKIARI_ENV_FILE" <<EOF
PUBLIC_ORIGINS=https://localhost:18443
DB_OWNER_PASSWORD_FILE=$OKIARI_STAGE_DIR/db-owner
DB_APP_PASSWORD_FILE=$OKIARI_STAGE_DIR/db-app
APP_PORT=18080
OKIARI_WEB_SUBNET=172.31.241.0/24
OKIARI_NGINX_IP=172.31.241.10
OKIARI_TEST_TLS_PORT=18443
EOF
)
setfacl -m u:10001:r-- "$OKIARI_STAGE_DIR/db-owner" "$OKIARI_STAGE_DIR/db-app"
```

サブネット・ポートの例を使う前に空きを確認する。上記ACLはrootful DockerのUID 10001向け。rootlessまたはuser namespaceを使う場合は、実際のマッピングを確認する。DB所有者とアプリ用資格は別ファイルに保ち、ホスト上で読める人とプロセスを制限する。Composeのファイル型secretsはホストファイルを暗号化しない。更新時は現在の資格情報を使い、ローテーションはDB担当者が別作業として行う。

| 設定 | 用途 |
| --- | --- |
| `COMPOSE_PROJECT_NAME`, `OKIARI_ENV_FILE` | シェルで明示する対象名と環境ファイル。プロジェクト名でネットワークとVolumeを分離する。 |
| `PUBLIC_ORIGINS` | ブラウザが使う正確なHTTPSオリジン。隔離は `https://localhost:18443`、公開時はチームが承認した `https://公開IP`。 |
| `DB_OWNER_PASSWORD_FILE`, `DB_APP_PASSWORD_FILE` | ホスト上の個別の絶対パス。移行コンテナは両方、APIはアプリ用だけを読む。 |
| `APP_PORT` | 同一ホストのプロキシが利用するNginxループバック側のポート。APIとDBのホスト側ポートは設定しない。 |
| `OKIARI_WEB_SUBNET`, `OKIARI_NGINX_IP` | 既存ネットワークと重複しないレンジと、その中でAPIが信頼するNginxの固定IP。 |
| `OKIARI_TEST_TLS_PORT` | 隔離用オーバーレイのループバックTLS。公開Caddyのポートは既存の管理手順で扱う。 |
| `OKIARI_IMAGE_TAG` | デプロイスクリプトは常にフルSHAを指定する。手動のCompose操作でも同じSHAを指定する。 |

## 隔離デプロイと初回スモーク

```sh
bash deploy-rental-server.sh --existing-proxy "$OKIARI_DEPLOY_SHA"
export OKIARI_IMAGE_TAG="$OKIARI_DEPLOY_SHA"
stage=(docker compose -p "$COMPOSE_PROJECT_NAME" --env-file "$OKIARI_ENV_FILE" -f docker-compose.prod.yml)
"${stage[@]}" run --rm --no-deps migrate python -m app.manage seed --demo
"${stage[@]}" run --rm --no-deps migrate python -m app.manage bootstrap-admin admin@example.org '隔離試験の管理者'

tls=("${stage[@]}" -f docker-compose.test.yml)
"${tls[@]}" build caddy
"${tls[@]}" up -d --no-build --pull never --no-deps caddy
# Caddyの内部CA生成後に取得する。初回直後にファイルがなければログ確認後に再試行する。
"${tls[@]}" cp caddy:/data/caddy/pki/authorities/local/root.crt "$OKIARI_STAGE_DIR/stage-root.crt"
curl --noproxy '*' --cacert "$OKIARI_STAGE_DIR/stage-root.crt" --fail https://localhost:18443/api/ready
```

この流れは合成データを使う初回試験用。管理者パスワードは対話で入力する。実データを移す空DBでは `seed` と `bootstrap-admin` を先に実行しない。既存データがない新規運用の場合は `seed` を `--demo` なしで実行し、管理者を登録する。 [実データの移行と照合](migration.md)

VPS上の隔離環境は、担当者の端末から `ssh -N -L 127.0.0.1:18443:127.0.0.1:18443 運用者@公開IP` で接続する。試験CAの公開証明書だけを限定した端末・ブラウザプロファイルで信頼し、`https://localhost:18443` で確認する。既存の公開Caddyと証明書Volumeはこの工程で切り替えない。

### 切り替え前の確認

- Docker上でDB、移行、API、Nginxの状態を確認する。DBとAPIは公開ポートなし、Nginxと隔離TLSはループバックのみ。試験CAのHTTPSで `/api/ready` が200、未認証の `/api/auth/me` が401、`/api/docs` と `/api/openapi.json` が404。実行時は `OKIARI_ENV=production`、本番ビルドを使用する。旧Supabase APIキーは不要。
- `/api/ready` は接続・起動確認。初期管理者でログインし、全4ボードとマスターを確認して業務受入とする。4ロールで担当店舗の閲覧・編集、業務ロック、権限不足時の拒否、ログアウトを確認する。
- 2画面でWSSの接続、同一セルのプレビュー・保存、IME、切断後の再同期を確認する。CSP、Cookie、キャッシュ、実クライアントIP、HTTPS転送も確認する。 [認証・認可の契約](auth.md)・[回帰試験](test-report.md)

## 更新、復元、障害時の手順

更新前にバックアップを作成し、現在のSHA・実イメージ・環境ファイル・接続先Volumeを確認する。旧環境と新環境で同じポート、ネットワーク、Volume、Caddyの証明書保管先、秘密ファイルを共有しない。更新はComposeプロジェクトごとに担当者1名と作業時間を定め、同じ対象に対する更新・復元・ローテーションを並行させない。候補を前と同じプロジェクト、同じ環境ファイルに適用する場合は、既存DBと保存データを引き継ぐ。スクリプトは稼働DBコンテナを保ち、マイグレーションの成功後にアプリを切り替える。既存Volumeだけが残っている場合は処理が停止する。記録済みのDBイメージで先に復旧し、DBイメージを更新する場合はバックアップ・互換性・停止枠を別途承認する。

```sh
git fetch origin codex/postgresql-selfhosted
git switch --detach "$OKIARI_DEPLOY_SHA"
bash scripts/backup.sh /private/backup.pgdump.age /private/age-recipients
sha256sum /private/backup.pgdump.age
bash deploy-rental-server.sh --existing-proxy "$OKIARI_DEPLOY_SHA"
```

`/private` は権限を限定したバックアップ領域の例。鍵は管理用端末で `age-keygen -o age-identity`、受信者リストは `age-keygen -y age-identity` で作り、VPSには受信者リストだけを用意する。バックアップのSHA-256は組織の保護された運用記録に残し、復元前に照合する。ageの暗号化は保管・転送時の内容を保護する。組織が作成し、由来と完全性を確認したアーカイブを復元する。 [PostgreSQLの復元に関する注意](https://www.postgresql.org/docs/17/app-pgrestore.html)

復元プロジェクトには別の.env、秘密とVolumeを用意し、DBサービスだけを起動する。`OKIARI_SOURCE_PROJECT` にバックアップ元を指定する。別ホストのバックアップで当該Dockerホストに元コンテナが存在しない場合は、出所の照合後に明示的に `OKIARI_RESTORE_OFF_HOST=1` を指定する。復元用の環境ファイルには前表の必須項目を設定する。

```sh
export OKIARI_SOURCE_PROJECT="$COMPOSE_PROJECT_NAME"
export COMPOSE_PROJECT_NAME=okiari-pg-restore
export OKIARI_ENV_FILE=/srv/okiari/pg-restore/compose.env
restore=(docker compose -p "$COMPOSE_PROJECT_NAME" --env-file "$OKIARI_ENV_FILE" -f docker-compose.prod.yml)
"${restore[@]}" up -d --wait db
bash scripts/restore.sh /private/backup.pgdump.age /private/age-identity okiari_restore_check
"${restore[@]}" run --rm --no-deps -e DATABASE_URL=postgresql://okiari_owner@db/okiari_restore_check \
    migrate python -m app.manage migrate
```

復元先は `okiari_restore_check`。通常APIの接続先 `okiari` とは別DBなので、照合とスモークは復元専用の接続を明示して行う。新規バックアップはセッションとその編集レシートの行を除外し、旧バックアップからの復元時もセッションを消去する。UUID・件数・制約・店舗割当・業務履歴・監査、セッション0件を確認し、新規ログインと全4ボードを照合する。復元失敗時は作成済みの試験DBを公開経路に接続せず、原因を確認して別の新規DB名で再試行する。

照合済みの復元DBでサービスを再開すると承認された場合は、同じ復元専用プロジェクトのまま、試験ログインからログアウトする。Composeの標準接続先名に復元DBを移して起動する。復元プロジェクトにアプリコンテナがなく、初期化直後の `okiari` にユーザーテーブルがなく、`okiari_restore_empty` が存在しない場合だけ実行する。元のプロジェクトとVolumeを保持する。

```sh
(
    set -e
    app_containers=$("${restore[@]}" ps --all --quiet backend frontend)
    test -z "$app_containers"
    empty=$("${restore[@]}" exec -T db psql -X -At -v ON_ERROR_STOP=1 \
        -U okiari_owner -d okiari -c 'SELECT count(*) FROM pg_stat_user_tables')
    test "$empty" = 0
    "${restore[@]}" exec -T db psql -X -v ON_ERROR_STOP=1 -U okiari_owner -d postgres -c \
        'BEGIN; ALTER DATABASE okiari RENAME TO okiari_restore_empty; ALTER DATABASE okiari_restore_check RENAME TO okiari; COMMIT;'
    bash deploy-rental-server.sh --existing-proxy "$OKIARI_DEPLOY_SHA"
)
```

復元側の `/api/ready`、新規ログイン、業務データ、WSSを再確認する。公開経路を切り替える場合は書き込み凍結と差分保全を確認し、[本番の切り替えと復旧](migration.md#本番の切り替えと復旧) の承認後に実施する。

障害時は `docker compose ps`、`docker compose logs --tail 100`、`/health`、`/ready`、Caddyログを確認する。起動やマイグレーション失敗時は、新版の起動状態とDB履歴を調べ、復旧先を決める。適用済みの未知のマイグレーションや欠番は拒否される。既存DBを再作成せず、過去SHAで再起動する場合は現DBのスキーマ互換性を先に確認する。書き込み開始後の新旧差分は [切り戻し手順](migration.md#本番の切り替えと復旧) に従って保全する。

同じPostgreSQLを使うアプリだけの切り戻しでは、対象プロジェクトと環境ファイルを元の値に戻し、`stage` を再定義する。旧版が現DBのデータとスキーマを扱える条件を事前検証し、移行履歴のファイル名・checksumと旧版の稼働イメージIDを照合する。`OKIARI_PREVIOUS_SHA` にそのフルSHAを設定してから実行する。

```sh
"${stage[@]}" exec -T db psql -X -U okiari_owner -d okiari \
    -c 'SELECT name, checksum FROM migrations.applied ORDER BY name'
OKIARI_IMAGE_TAG="$OKIARI_PREVIOUS_SHA" "${stage[@]}" up -d --wait --no-deps --no-build --pull never backend frontend
```

切り戻し後は `/api/ready`、イメージID、ログイン、WSSと保存済みの業務データを確認する。

## 本番公開の最終承認

本番は合成用の隔離プロジェクトとは別に、対象名、未使用のNginxループバックポート、ネットワーク、秘密とVolumeを割り当てる。承認された場合に限り、既存CaddyからそのループバックのNginxへ接続する。既存Caddyがホストネットワークである想定を、現在の構成で確認する。公開用の [Caddyfile例](../infra/Caddyfile.example) の接続先を採用ポートに合わせる。Caddyはクライアントの転送元を上書きし、Nginxが内部APIへ転送する。公開IPを SAN に含む証明書のチェーン、有効期限、無SNIクライアント、ACME更新（短期証明書）、WSSを実端末で確認する。Caddyの管理APIが無効なら、変更手順はVPS担当者の再起動・切り戻し手順に従う。 [Let’s EncryptのIP証明書](https://letsencrypt.org/2026/03/11/shorter-certs-certbot)・[Caddy TLS設定](https://caddyserver.com/docs/caddyfile/directives/tls)

- **セキュリティ承認**。Caddyとほかの依存の未解決Critical・Highを解消し、残すMediumは人間が承認する。必要な診断と未実施範囲、最終SHAのCIを確認する。 [監査結果](security/security-review.md)
- **実環境受入**。4GB・4 vCPUで容量余力、TLS公開を確認。通常30人でプレビューp95 300ms以内、観測率・操作成功率99%以上、保存・他端末確定値反映p95 2秒以内、初期表示・再同期p95 3秒以内、認可違反・意図しない確定値消失0件。50人追加負荷の既知の未達と影響を承認記録に残す。
- **切替承認**。暗号化復元、実データ移行、4ロール、旧版への復帰条件を確認し、役割分担、RPO/RTO、停止時間、公開経路を承認する。更新・移行後はCaddyのTLSと更新失敗、HTTP 5xx、WS再接続率、DBプール待ち、ディスク容量、メモリ、ログとバックアップ保管を監視する。 [移行と運用の判定](migration.md)
