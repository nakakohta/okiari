# okiari

飲食業務の報告、在庫管理、共同編集を行うアプリです。画面は Vue 3 / Vite、API と WebSocket は FastAPI、認証・データ・リアルタイム通知は Supabase を使用します。

## 設定

Docker Compose では `.env.example` をルートの `.env` にコピーして設定します。直接起動する場合は、Vite 用の `VITE_*` 変数を `frontend/.env`、FastAPI 用の `SUPABASE_*` 変数を `backend/.env` に設定します。`backend/.env.example` も参照してください。

| 変数 | 用途 |
| --- | --- |
| `VITE_SUPABASE_URL` | ブラウザから接続する Supabase プロジェクト URL |
| `VITE_SUPABASE_PUBLISHABLE_KEY` | ブラウザ公開用の publishable key |
| `SUPABASE_URL` | FastAPI から接続する Supabase プロジェクト URL |
| `SUPABASE_SERVICE_ROLE_KEY` | FastAPI 専用の秘密鍵。ブラウザには公開しない |
| `VITE_API_BASE_URL` | 開発時に API が別のホストにある場合の URL。省略時は同じホストの 18000 番ポートを使用。本番用 Compose は同一オリジンの `/api` を使用 |
| `POSTGRES_PASSWORD` | 開発用 Compose のローカル PostgreSQL を初期化するパスワード |
| `CORS_ORIGINS` | 開発時に許可する画面の URL。カンマ区切り |

Supabase には `supabase/migrations` のマイグレーションを適用してください。`.env` は Git に含めないでください。

## ローカル開発

Node.js 22、npm、Python 3.13、uv が必要です。上記のとおり `frontend/.env` と `backend/.env` を用意します。

```sh
npm ci
npm --workspace frontend run dev
```

別のターミナルで:

```sh
cd backend
uv sync
uv run uvicorn app.main:app --host 127.0.0.1 --port 18000
```

画面は `http://localhost:5173`、API ヘルスチェックは `http://127.0.0.1:18000/health` です。LAN 内で共同編集を試す場合は `npm --workspace frontend run dev:shared` と、FastAPI の `--host 0.0.0.0` を使います。

Docker Compose で開発する場合は、ルートの `.env` を用意して次を実行します。

```sh
docker compose up --build
```

開発用 Compose では `POSTGRES_PASSWORD` に開発用のパスワードを設定します。画面は `http://localhost:5173`、API ヘルスチェックは `http://localhost:18000/health` です。PostgreSQL の `5432` 番ポートも同じホスト内で利用できます。LAN 内の端末で開発中の画面を試す場合は、その LAN 内でのみ使うホストの IP を `DEV_BIND_ADDRESS` に設定できます。

## レンタルサーバーへの配信

Docker Engine と Docker Compose 2.24.4 以降が使える Ubuntu VPS が対象です。リポジトリ直下の `.env` に Supabase の設定を入れ、必要なマイグレーションを適用します。

新規に HTTPS で公開する場合は、ドメインの DNS を VPS に向け、TCP 80・443 番を開けます。両ポートが空いている状態で次を実行すると、Caddy が TLS 証明書を取得・更新します。

```sh
sudo bash deploy-rental-server.sh app.example.com
```

既存の Caddy で HTTPS を公開している VPS では、既存の URL と TLS 設定を使い、次のコマンドで本番用アプリを起動します。

```sh
sudo bash deploy-rental-server.sh --existing-proxy
```

起動後、VPS 内で `http://127.0.0.1:8080/api/health` を確認します。Caddy がホストネットワークを使用している構成では、サイトブロックの転送先を `reverse_proxy 127.0.0.1:8080` に統一します。`/api` を含むパスと WebSocket は本番用 Nginx が処理します。開発サーバーの `5173` と FastAPI の `18000` に分けて転送していた場合は、その転送ルールをこの1行に差し替えます。

切り替え後は、証明書検証を有効にした状態で `https://公開ホスト/api/health` とログイン後の画面を確認します。旧コンテナの所属プロジェクトとポート割当を確認し、不要になった `5173`、`18000`、`5432` の公開を停止します。ローカル PostgreSQL を使用していた場合は、停止やパスワード変更の前に利用先とバックアップを確認します。既存の DB ボリュームのパスワードは、`.env` の変更だけでは切り替わりません。

更新時はソースを更新し、初回と同じコマンドを再実行します。

フロントエンドの Supabase URL と publishable key を変更した場合は再ビルドします。`SUPABASE_SERVICE_ROLE_KEY` はバックエンドの実行環境だけに渡されます。

Nginx 以外の静的ホスティングを使う場合は `npm run build` で生成される `frontend/dist` を配信します。Vue Router の画面パスを `index.html` にフォールバックさせ、API と `/ws/` を FastAPI に転送してください。API が別のオリジンにある場合は、ビルド時に `VITE_API_BASE_URL` を FastAPI の公開 URL に設定します。

共同編集を更新する際は、新しい FastAPI とフロントエンドを、Supabase の Realtime 送信制限・ドリンク補充の店舗別購読マイグレーションと同じリリースで反映してください。Edge Functions を公開している環境では `private-workspace-api` も更新してください。

## 検証

```sh
npm run build
npm run test:realtime
cd backend && uv run python -m unittest discover -s tests
```
