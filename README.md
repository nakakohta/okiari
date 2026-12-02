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
| `VITE_API_BASE_URL` | 開発時に API が別のホストにある場合の URL。省略時は同じホストの 18000 番ポートを使用 |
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

画面は `http://localhost:5173`、API ヘルスチェックは `http://localhost:18000/health` です。Compose のフロントエンドはルート `.env` の公開用 `VITE_*` 変数だけを受け取り、バックエンドは Supabase のサーバ用変数を受け取ります。

## レンタルサーバーへの配信

Docker Compose と HTTPS リバースプロキシが利用できるレンタルサーバーを想定しています。本番用のコンテナは Vite の静的ファイルを配信し、API と WebSocket を FastAPI に転送します。ルートの `.env` に外部 Supabase の設定を入れ、サーバー上で次を実行します。

```sh
docker compose --env-file .env -f docker-compose.prod.yml up --build -d
```

サーバー上のヘルスチェックは `http://127.0.0.1:8080/health` です。ホスト側のリバースプロキシで公開ドメインの TLS 証明書を設定し、すべてのパスを `http://127.0.0.1:8080` に転送します。`/ws/` への転送には WebSocket のアップグレードを許可してください。`APP_PORT` を変更した場合は転送先のポートも合わせます。公開後は `https://公開ドメイン/health` で疎通を確認できます。

フロントエンドの Supabase URL と publishable key を変更した場合は再ビルドします。`SUPABASE_SERVICE_ROLE_KEY` はバックエンドの実行環境だけに渡されます。

Nginx 以外の静的ホスティングを使う場合は `npm run build` で生成される `frontend/dist` を配信します。Vue Router の画面パスを `index.html` にフォールバックさせ、API と `/ws/` を FastAPI に転送してください。API が別のオリジンにある場合は、ビルド時に `VITE_API_BASE_URL` を FastAPI の公開 URL に設定します。

共同編集のプレビューを更新する際は、新しい FastAPI とフロントエンドを、Supabase の Realtime 送信制限マイグレーションと同じリリースで反映してください。Edge Functions を公開している環境では `private-workspace-api` も更新してください。

## 検証

```sh
npm run build
npm run test:realtime
cd backend && uv run python -m unittest discover -s tests
```
