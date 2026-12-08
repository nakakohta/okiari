# okiari

沖縄アリーナの飲食業務で、食数、補充、棚卸を共同編集するアプリです。Vue と FastAPI が同一オリジンで動作し、PostgreSQL 17 がアプリデータとセッションを保持します。

## 開発起動

1. `.env.example` を `.env` にコピーし、開発用 DB パスワードをそれぞれ設定します。アプリ用は20文字以上です。
2. `docker compose -p okiari-dev up -d --build` を実行します。
3. 新規の開発 DB を初期化します。初回のみ実行します。

   ```sh
   docker compose -p okiari-dev run --rm migrate python -m app.manage seed --demo
   docker compose -p okiari-dev run --rm migrate python -m app.manage bootstrap-admin admin@example.org 管理者
   ```

4. `http://localhost:5173` を開きます。同一オリジンの `/api` が Vite から FastAPI に転送されます。隔離 LAN で試す場合は `DEV_BIND_ADDRESS` と `DEV_PUBLIC_ORIGINS` に実際の開発オリジンを指定します。

## 確認コマンド

```sh
npm ci
npm run build
npm run test:realtime
cd backend
uv sync --locked
uv run --frozen python -m unittest discover -s tests
```

合成 DB を使う結合試験と試験結果は [検証記録](docs/test-report.md) を参照してください。

- [業務要件と受入試験](docs/requirements.md)
- [構成と PostgreSQL](docs/architecture.md)
- [認証・認可](docs/auth.md)
- [共同編集](docs/realtime.md)
- [データ移行と切り戻し](docs/migration.md)
- [本番構築と日常運用](docs/deployment.md)
