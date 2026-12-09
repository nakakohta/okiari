# 構成と PostgreSQL

```mermaid
flowchart LR
  Browser["ブラウザ"] -->|HTTPS・WSS| Caddy
  Caddy -->|loopback| Nginx
  Nginx -->|"/api を転送"| FastAPI
  FastAPI -->|Psycopg pool| PostgreSQL
  PostgreSQL -->|トランザクション後の通知| FastAPI
  Migration["一回実行の migration"] --> PostgreSQL
```

既存 FastAPI の同期ビジネス処理には Psycopg 3 の同期プールを採用しました。asyncpg は全同期ハンドラの書き換えが必要で、ORM の導入は既存 SQL 制約の維持に必要なかったためです。WebSocket と DB リスナーを別の実行経路に置きます。接続プール最大12、DB 最大40接続、shared_buffers 128MB。ボード単位のアドバイザリロックを使い、スナップショットと書き込みの照合、確認、クリア、復元、並び替えをトランザクション化します。SQL の値はプレースホルダで渡し、動的テーブルはアプリ内の許可リストを経由します。

```mermaid
erDiagram
  LOCAL_IDENTITIES ||--o| APP_USERS : profile
  APP_ROLES ||--o{ APP_USERS : role
  APP_USERS ||--o{ APP_SESSIONS : sessions
  APP_USERS ||--o{ USER_STORE_ASSIGNMENTS : grants
  STORES ||--o{ USER_STORE_ASSIGNMENTS : store
  STORES ||--o{ MEAL_REPORTS : reports
  PRODUCTS ||--o{ INVENTORIES : balance
  SHARED_BOARDS ||--o{ BOARD_SNAPSHOTS : history
  SHARED_BOARDS ||--o{ DTable_ROWS : drink
  MDTABLE_ROWS ||--o{ MDTABLE_CELLS : row
  MDTABLE_COLUMNS ||--o{ MDTABLE_CELLS : column
  MFTABLE_SECTIONS ||--o{ MFTABLE_ROWS : section
  MFTABLE_ROWS ||--o{ MFTABLE_CONTAINERS : containers
```

DDL は [マイグレーション](../backend/migrations) にあります。旧DB 17.11 のカタログで23業務テーブルを照合し、22永続テーブルを移行対象に採用。旧 Auth への UUID FK をローカルIDへ置き換えました。アプリの認可を唯一の外部アクセス経路とし、アプリ用 PostgreSQL ロールの DDL、ロール作成、superuser、バイパス権限を分離しました。Supabase Auth に依存する RLS と Data API 用 GRANT は移植していません。DB を公開する構成への変更には改めて RLS とロール設計が必要です。

PostgreSQL 17.12 は旧DBと同メジャーで、Alpine 3.24 の公式イメージを起点に配布済み OS 修正を固定しました。標準の PostgreSQL と論理ダンプを使い、新規 Volume `postgres17_alpine_data` / `postgres17_alpine_dev_data` に移行します。旧16系やglibc構成のデータディレクトリは別Volumeとして保全します。[PostgreSQL 保守期間](https://www.postgresql.org/support/versioning/) · [公式イメージ](https://hub.docker.com/_/postgres)
