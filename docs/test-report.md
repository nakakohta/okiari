# 移行検証記録

## 対象とベースライン

基準 `524259d1bd10f7dcee0e81b33639122a79f45146`。2026-12-08 JST、Windows + Docker Desktop 29.9.3 の Linux コンテナ、PostgreSQL 17.12。別の Compose プロジェクトと合成データで検証。旧DBはカタログと集計のみを照合し、public 23テーブル、移行履歴11件、プロフィール6件、プロフィールなし1件を確認。対応 bcrypt 形式・メール・状態の条件を満たしたプロフィールは6件。ハッシュ、メール、業務レコード、旧セッションの実データ抽出は未実施。旧Edge 2関数はいずれも ACTIVE、実際の利用経路とデプロイ内容の照合は残件です。

旧版の `npm run build` と `npm run test:realtime` は成功（17件）。バックエンドは旧環境変数なしで4モジュールがインポート失敗。ダミーのループバック値で再実行した際は29件以上の進行を観測し、完走結果は取得できませんでした。旧Supabaseのサービスを通した同条件の負荷は未実施。

## 実装の検証

| 検証 | 状態・証拠 |
| --- | --- |
| `npm run build`、`npm run test:realtime` | Pass。Vue の型チェックと本番出力、ライブ入力、プレビュー失効、再接続をまたぐIME、スナップショット修復、JST 日付境界の20件 |
| `uv run --frozen python -m unittest discover -s tests` | Pass。隔離実DBで53件。同一セルの遅延・重複、別フィールド、店舗範囲、ロック、期限、失効、管理者競合、切断中の編集の競合拒否、合成データ、CLIでの管理者復旧を確認 |
| 移行 dry-run・再実行 | Pass。合成23ファイル（22永続テーブル＋ID）、型・行ハッシュ・件数の一致。破損バンドルのロールバック、UUID・論理削除・監査・シーケンスを確認 |
| Compose 開発・本番相当 | Pass。開発用の同一オリジンプロキシ、非公開 API/DB、127.0.0.1 のみ公開、初回起動と更新。Caddy の隔離CAによる HTTPS と WSS |
| Chromium | Pass。Chromeデスクトップと Pixel 7 のモバイル表示で各8画面、合成IME、失効後の確定値復元、保存、再読み込み、再接続時の新規入力を確認。切断をまたぐIMEの確定は、別端末の先行更新があると409で拒否され、先行値を再表示。最終版の再接続と再取得は1サンプル148ms |
| 固定SHAのデプロイと migration 失敗復旧 | Pass。隔離環境で `bash deploy-rental-server.sh --existing-proxy 1d647a0dfb7cfd4cb40e5f2bdcc67523482861fd` のイメージIDと `/api/ready` を確認。不正な合成DB設定ではDDLをロールバックし、APIが起動しないことを確認。秘密ファイルを修正し、migration と API を再作成して起動を確認 |
| DB停止と再起動 | Pass。隔離DB停止中に `/health` が200、`/ready` が503。DB再起動後に `/ready` が200に復旧 |
| バックアップ・復元 | Pass。`pg_dump` / `pg_restore` と age 1.3.2。隔離した別Composeの PostgreSQL 17.12 ICU `en-US` に復元し、合成ユーザー51件、ボード4件、復元後セッション0件を照合 |
| GitHub Actions | [PostgreSQL integration](https://github.com/nakakohta/okiari/actions/runs/47973190041) が実装SHA `0219b03ce7d8584dc418f48904f48d27bc78cfb0` で成功 |

ブラウザ補助コマンドは `uvx --with playwright==1.65.3 python backend/tests/browser_smoke.py --output <隔離証跡ディレクトリ>`。試験はローカル HTTPS と合成アカウント専用です。ブラウザ試験だけは検証環境の内部CAを許容し、負荷ツールの HTTPS/WSS 接続は内部CAを指定して証明書を検証しました。

## 性能

`docker-compose.prod.yml` に `docker-compose.test.yml` を追加。DB・API・Nginx・Caddyの稼働時の上限は合計4 vCPU・3 GiB。ホストは別途 Docker Desktop を運用し、VPSでの物理メモリの上限と一致する設定ではありません。負荷はループバック TLS 経由、30／50の個別利用者として補充と棚卸を編集。共有フィールドの競合と複数店舗・別フィールドを含みます。

| 試験 | 入力 | 観測配送 | プレビュー p95 | 確定 p95 | 意図しない確定値 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 30人・変更前、25秒 | 434 | 21 | 608.11 ms | 516.97 ms | 0 |
| 30人・配信認可集約後、45秒 | 997 | 997 | 87.17 ms | 235.77 ms | 0 |
| [30人・初回30分](evidence/load-first-30.json) | 39,522 | 39,522 | 88.12 ms | 246.25 ms | 0 |
| [30人・中間30分](evidence/load-intermediate-30.json) | 39,057 | 39,053 | 138.66 ms | 288.92 ms | 0 |
| [30人・OS更新後30分](evidence/load-patched-30.json) | 37,283 | 37,214 | 358.08 ms | 451.15 ms | 0 |
| [30人・ICU候補30分](evidence/load-icu-30.json) | 32,338 | 23,219 | 304.14 ms | 437.46 ms | 0 |
| [30人・最終コード75秒](evidence/load-reconnect-30.json) | 1,435 | 1,435 | 334.11 ms | 473.94 ms | 0 |
| [30人・単独3分](evidence/load-quiet-30.json) | 3,906 | 3,906 | 123.96 ms | 265.00 ms | 0 |
| [30人・単独90秒、観測窓2秒](evidence/load-observed-30.json) | 2,001 | 2,001 | 67.58 ms | 214.91 ms | 0 |
| [50人・初回2分](evidence/load-first-50.json) | 3,349 | 3,115 | 1,063.33 ms | 699.40 ms | 0 |
| [50人・中間2分](evidence/load-intermediate-50.json) | 2,825 | 2,234 | 1,683.00 ms | 974.68 ms | 0 |
| [50人・OS更新後2分](evidence/load-patched-50.json) | 2,334 | 2,210 | 1,582.60 ms | 1,283.98 ms | 0 |
| [50人・候補2分](evidence/load-icu-50.json) | 3,579 | 2,745 | 659.31 ms | 629.31 ms | 0 |
| [50人・最終コード2分](evidence/load-reconnect-50.json) | 3,031 | 2,316 | 618.03 ms | 712.93 ms | 0 |
| [50人・単独90秒、観測窓2秒](evidence/load-observed-50.json) | 3,301 | 3,301 | 110.54 ms | 266.14 ms | 0 |

配信直前に利用者ごとに問い合わせる二重の認可を、受信候補のまとめ照会に変更しました。`1d647a0` 以降は12msの待機で最大32イベントを集約します。キュー滞留と権限変更後は再照会します。30人のICU候補30分試験はプレビュー p95 304.14ms、観測72%で Fail、HTTPエラー0件、正常競合483件、意図しない確定値0件。50人は参考に同じプレビュー300ms目標と99%観測率を適用しました。観測数は各入力に割り当てた1受信者が観測窓内に受け取った件数です。初回から単独3分までの試験は保存応答と通知の観測完了までを観測窓に使用しました。最後の単独試験では観測窓を2秒に固定。30人・50人とも Pass、プレビュー観測率100%、WebSocket切断・HTTPエラー・意図しない確定値は0件でした。固定窓を使った30分試験は未実施です。各JSONに p50/p95/p99 と件数を記録しています。店舗権限の拒否、クリア、業務ロックは別の結合試験で確認しました。

初回 API、別利用者のWebSocket受信、保存応答、確定通知の合図を測定しました。ブラウザの初期描画・確定値反映・回線回復の p95、VPSでの性能、旧版の同条件比較は Not run です。負荷ツールの接続・時刻測定は同一 Windows ホストで実行し、一部の試験は独立した別の負荷検証とホストを共有しました。30人単独3分は目標内でした。30分の試行で300msを超えた条件があり、持続負荷で安定して満たすかは未確定です。

ICU構成の30人試験で `docker stats` を28回採取。1コアを100%としたCPUピークは PostgreSQL 65.21%、FastAPI 133.07%、Nginx 10.46%、Caddy 31.62%。各サービスのメモリ表示ピークは80.75、61.79、4.67、28.95 MiB。DB接続は採取用を含め最大14、未取得のロックは瞬間最大7、デッドロック・OOM・コンテナ再起動は0。DBサイズの採取内最大は22,533,811バイト。1回の採取でDBコンテナとCaddyにそれぞれ約1.17 MiBと24 KiBのswapがあり、APIとNginxは0でした。試験途中のログに PoolTimeout と配信認可エラーは0件。プール待ちとプロセスRSSの分布は未測定です。 [リソース証跡](evidence/resources-icu-30.json)

```sh
# Bash。隔離用 .env は合成DBの秘密ファイルと PUBLIC_ORIGINS=https://localhost:18443 を指定する。
umask 077
probe=$(mktemp -d)
compose=(docker compose -p okiari-perf --env-file .env.perf -f docker-compose.prod.yml -f docker-compose.test.yml)
"${compose[@]}" up -d --build --wait
"${compose[@]}" run --rm migrate python -m app.manage seed --demo
"${compose[@]}" run --rm --user "$(id -u):$(id -g)" \
  -v "$PWD/backend/tests/load_live_collaboration.py:/app/probe.py:ro" \
  -v "$probe:/probe" migrate python /app/probe.py provision /probe/fixtures.json --isolated synthetic
"${compose[@]}" cp caddy:/data/caddy/pki/authorities/local/root.crt "$probe/root.crt"
cd backend
uv run --frozen python -m tests.load_live_collaboration run "$probe/fixtures.json" --ca "$probe/root.crt" --clients 30 --duration 1800
uv run --frozen python -m tests.load_live_collaboration run "$probe/fixtures.json" --ca "$probe/root.crt" --clients 50 --duration 120
```

合成セッションファイルは試験環境の外へ共有しません。試験用のパス設定は [デプロイ手順](deployment.md) と同様に読み取り権限を確認します。

## セキュリティ

- npm 11.7.0 の初回 `npm audit` は22件（Critical 2、High 9）。互換範囲で Vue、Vite などの固定依存を更新し、0件を確認。
- pip-audit 2.10.1 の初回は6パッケージ14件（プラットフォーム依存の重複を含む）。Python の不要依存を削減し、固定依存更新後は0件。
- Pass。Bandit 1.9.4 の `-r app -ll -ii` は `e4e5fd7` の2,909行で指摘0件。固定した本番Python依存に対する pip-audit 2.10.1、両方の npm ロックに対する npm audit も0件。
- Fail。Trivy 0.77.0 の最終再診断で、FastAPI、Nginx 1.30.8、PostgreSQL 17.12の実行イメージは High/Critical 0件。隔離試験の Caddy 2.11.9 には High 2件。Go JOSE v3 の修正版は掲載されておらず、x/net の修正版は0.62.0です。既設Caddyのバイナリの版と実構成での影響は VPS で確認待ちです。 [Go JOSE CVE-2026-116587](https://github.com/go-jose/go-jose/security/advisories/GHSA-mgcc-cww5-fp2q)・[Go CVE-2026-78661](https://pkg.go.dev/vuln/GO-2026-6860)
- 設定の High 指摘 DS-0002 は PostgreSQL 公式エントリーポイントの起動時root 1件。ボリューム初期化・所有権設定のあと `su-exec` で権限を落とし、稼働時の PostgreSQL が UID 70 であることを確認しました。
- OWASP ZAP 2.17.1 の受動診断は隔離した未認証の入口8 URLを対象に実行。CSP と Permissions-Policy がない指摘を修正しました。再診断は Fail 0、Warning 4、Pass 64。残る注意はプライベートデータの `no-store`、Vue の動的スタイル用 `style-src 'unsafe-inline'`、SPA の検出、用途上未使用の COEP です。認証後の動的境界は実DBの結合試験とブラウザで検証しました。
- Gitleaks 8.30.0 は現在のスナップショットで0件、到達可能なGit履歴で指摘2件。基準にも同じ2件があり、値を表示せず Supabase のクライアント配布用 publishable 形式と分類しました。
- Codex Security のローカル差分診断は現用worktreeと一時チェックアウトの両方で Git HEAD を解決できず Blocked。Daybreak もアクセス未付与です。GitHub のセキュリティレビュー依頼には通常のコードレビュー結果が返り、専用セキュリティ結果は未取得。コードレビューで指摘されたプレビュー失効後の表示、切断中の入力保持、再接続をまたぐIMEの更新番号を修正して回帰を実施しました。 [プレビュー失効](https://github.com/nakakohta/okiari/pull/25#discussion_r4834959343)・[切断中の入力](https://github.com/nakakohta/okiari/pull/25#discussion_r4835118648)・[IME変換](https://github.com/nakakohta/okiari/pull/25#discussion_r4835187628)
- GitHub Codex Code Review は実装の最終SHA `0219b03` に対して完了し、追加指摘なし。 [レビュー結果](https://github.com/nakakohta/okiari/pull/25#issuecomment-7503930632)

## 本番前の残件

本番判断は保留。実VPSの公開IP証明書と更新、実データ抽出と切替、現場ネットワークのレイテンシ、iOS Safari と Android Chrome の実端末、旧版との同条件負荷、固定窓での持続負荷、業務側が決める集計定義は Not run。専用の独立セキュリティレビューは Blocked。承認手順は [移行と切り戻し](migration.md) を参照。
