# 移行検証記録

## 対象とベースライン

基準 `524259d1bd10f7dcee0e81b33639122a79f45146`。2026-12-08 JST、Windows + Docker Desktop 29.9.3 の Linux コンテナ、PostgreSQL 17.12。別の Compose プロジェクトと合成データで検証。旧DBはカタログと集計のみを照合し、public 23テーブル、移行履歴11件、プロフィール6件、プロフィールなし1件を確認。対応 bcrypt 形式・メール・状態の条件を満たしたプロフィールは6件。ハッシュ、メール、業務レコード、旧セッションの実データ抽出は未実施。旧Edge 2関数はいずれも ACTIVE、実際の利用経路とデプロイ内容の照合は残件です。

旧版の `npm run build` と `npm run test:realtime` は成功（17件）。バックエンドは旧環境変数なしで4モジュールがインポート失敗。ダミーのループバック値で再実行した際は29件以上の進行を観測し、完走結果は取得できませんでした。旧Supabaseのサービスを通した同条件の負荷は未実施。

## 実装の検証

| 検証 | 状態・証拠 |
| --- | --- |
| `npm run build`、`npm run test:realtime` | Pass。Vue の型チェックと本番出力、ライブ入力、スナップショット修復、JST 日付境界の18件 |
| `uv run --frozen python -m unittest discover -s tests` | Pass。隔離実DBで51件。同一セルの遅延・重複、別フィールド、店舗範囲、ロック、期限、失効、管理者競合、合成データ |
| 移行 dry-run・再実行 | 合成23ファイル（22永続テーブル＋ID）、型・行ハッシュ・件数の一致。破損バンドルのロールバック、UUID・論理削除・監査・シーケンスを確認 |
| Compose 開発・本番相当 | Pass。開発用の同一オリジンプロキシ、非公開 API/DB、127.0.0.1 のみ公開、初回起動と更新。Caddy の隔離CAによる HTTPS と WSS |
| Chromium | Chrome デスクトップと Pixel 7 のモバイル表示エミュレーション。業務・管理への画面遷移、合成IMEイベントの別端末表示、変換確定・保存・再読み込みを確認 |
| バックアップ・復元 | `pg_dump` / `pg_restore` を別DBへ適用。age 1.3.2 で暗号化し、別Composeから復元。合成ユーザー51件、ボード4件、復元後セッション0件 |
| GitHub Actions | 初回 Draft の [PostgreSQL integration](https://github.com/nakakohta/okiari/actions/runs/47964736898) が成功 |

ブラウザ補助コマンドは `uvx --with playwright==1.65.3 python backend/tests/browser_smoke.py --output <隔離証跡ディレクトリ>`。試験はローカル HTTPS と合成アカウント専用です。ブラウザ試験だけは検証環境の内部CAを許容し、負荷ツールの HTTPS/WSS 接続は内部CAを指定して証明書を検証しました。

## 性能

`docker-compose.prod.yml` に `docker-compose.test.yml` を追加。DB・API・Nginx・Caddyの稼働時の上限は合計4 vCPU・3 GiB。ホストは別途 Docker Desktop を運用し、VPSでの物理メモリの上限と一致する設定ではありません。負荷はループバック TLS 経由、30／50の個別利用者として補充と棚卸を編集。共有フィールドの競合と複数店舗・別フィールドを含みます。

| 試験 | 入力 | 観測配送 | プレビュー p95 | 確定 p95 | 意図しない確定値 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 30人・変更前、25秒 | 434 | 21 | 608.11 ms | 516.97 ms | 0 |
| 30人・配信認可集約後、45秒 | 997 | 997 | 87.17 ms | 235.77 ms | 0 |

前後の短時間比較から、配信直前に利用者ごとに問い合わせる二重のDB認可を、受信候補のまとめ照会に変更しました。有効な結果を即時配信し、キュー滞留と権限変更後には再照会します。45秒試験の確定通知合図 p95 は85.25ms、初回 API p95 は462.07ms。これらはブラウザ描画・確定値表示・回線回復の E2E p95 と区別します。通常の競合を成功と分けて記録し、別途店舗権限の否定試験を実行しました。

```sh
docker compose -p okiari-perf -f docker-compose.prod.yml -f docker-compose.test.yml up -d --build --wait
docker compose -p okiari-perf -f docker-compose.prod.yml -f docker-compose.test.yml run --rm migrate python -m app.manage seed --demo
# 負荷スクリプトと合成出力ディレクトリを migrate コンテナにマウントし、
# python /app/probe.py provision /probe/fixtures.json --isolated synthetic を実行
# Caddy の /data/caddy/pki/authorities/local/root.crt を取り出し、合成セッションファイルと一緒に保管
cd backend
uv run --frozen python -m tests.load_live_collaboration run <fixtures.json> --ca <root.crt> --clients 30 --duration 1800
uv run --frozen python -m tests.load_live_collaboration run <fixtures.json> --ca <root.crt> --clients 50 --duration 120
```

## セキュリティ

- npm 11.7.0 の初回 `npm audit` は22件（Critical 2、High 9）。互換範囲で Vue、Vite などの固定依存を更新し、0件を確認。
- pip-audit 2.10.1 の初回は6パッケージ14件（プラットフォーム依存の重複を含む）。Python の不要依存を削減し、固定依存更新後は0件。
- Bandit 1.9.4 の `-r app -ll -ii` で指摘なし。静的レビューと結合試験を組み合わせています。
- Codex Security の差分診断は現用worktreeと同一コミットの一時チェックアウトの両方で Git HEAD を解決できず開始できませんでした。Daybreak のアカウント確認もアクセス未付与。独立した Codex Security 診断は未実施です。
- Gitleaks 8.30.0 のGit履歴検査で指摘2件。基準でも同じ2件を確認し、値を表示せず Supabase のクライアント配布用 publishable 形式と分類しました。履歴の書き換えは行っていません。

## 本番前の残件

実VPSの公開IP証明書・更新、実データ抽出と切替、現場ネットワークのレイテンシ、iOS Safari と Android Chrome の実端末、旧版との同条件負荷、業務側が決める集計定義、一部の最小権限・障害パターンの組み合わせ、独立セキュリティレビュー。承認手順は [移行と切り戻し](migration.md) を参照。
