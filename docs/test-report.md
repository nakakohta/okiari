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
| [30人・単独30分、観測窓2秒](evidence/sustained-30-summary.json) | 40,018 | 40,018 | 72.18 ms | 221.21 ms | 0 |
| [50人・初回2分](evidence/load-first-50.json) | 3,349 | 3,115 | 1,063.33 ms | 699.40 ms | 0 |
| [50人・中間2分](evidence/load-intermediate-50.json) | 2,825 | 2,234 | 1,683.00 ms | 974.68 ms | 0 |
| [50人・OS更新後2分](evidence/load-patched-50.json) | 2,334 | 2,210 | 1,582.60 ms | 1,283.98 ms | 0 |
| [50人・候補2分](evidence/load-icu-50.json) | 3,579 | 2,745 | 659.31 ms | 629.31 ms | 0 |
| [50人・最終コード2分](evidence/load-reconnect-50.json) | 3,031 | 2,316 | 618.03 ms | 712.93 ms | 0 |
| [50人・単独90秒、観測窓2秒](evidence/load-observed-50.json) | 3,301 | 3,301 | 110.54 ms | 266.14 ms | 0 |

配信直前に利用者ごとに問い合わせる二重の認可を、受信候補のまとめ照会に変更しました。`1d647a0` 以降は12msの待機で最大32イベントをまとめて認可します。キュー滞留と権限変更後は再照会します。30人のICU候補30分試験はプレビュー p95 304.14ms、観測72%で Fail、HTTPエラー0件、正常競合483件、意図しない確定値0件。50人は参考に同じプレビュー300ms目標と99%観測率を適用しました。観測数は各入力に割り当てた1受信者が観測窓内に受け取った件数です。初回から単独3分までの試験は保存応答と通知の観測完了までを観測窓に使用しました。固定窓の試験と持続負荷の結果は下記を参照。店舗権限の拒否、クリア、業務ロックは別の結合試験で確認しました。

初回 API、別利用者のWebSocket受信、保存応答、確定通知の合図を測定しました。ブラウザの初期描画・確定値反映・回線回復の p95、VPSでの性能、旧版の同条件比較は Not run です。負荷ツールの接続・時刻測定は同一 Windows ホストで実行し、一部の旧試験は独立した別の負荷検証とホストを共有しました。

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

### 30分の再測定と72%の切り分け（2026-12-08）

**Pass。** PRの実装 `dba04d3` を維持し、4 vCPU、実行コンテナ合計3 GiB、合成データ、ループバック TLS、他の負荷試験なしで30人・30分を実行しました。2秒の観測窓で40,018件すべてを観測し、プレビュー p95 72.18ms、保存 p95 221.21ms。30秒区間で最も高いプレビュー p95 は199.98ms（開始120秒後、651件）。正常な確定競合682件、HTTPエラー・WebSocket切断・観測エラー・意図しない確定値は0件。 [集計](evidence/sustained-30-summary.json)・[応答時系列](evidence/sustained-30-latency.jsonl)

| 要因 | 確認結果 |
| --- | --- |
| 実配信の障害 | 今回はグローバルキューへ全40,018件入り、指定受信者も全件観測。グローバルと受信者別の最大深さは16/256と15/32で、あふれは0。旧試験の保存ログでWebSocketの受付30件、編集HTTPの成功64,676件が確認できました。旧ログから個別の受信や切断コードは復元できません。 |
| 正常な集約 | 今回は確定通知の合図39,337件のうち30,543件をキューへ投入し、同じ宛先の合図8,794件を集約しました。プレビューの `field_changed` は別経路で全件キューへ入りました。 |
| 観測窓 | 旧プローブは保存応答と確定通知の観測終了時にプレビューの追跡を打ち切っていました。今回の同一リクエストに旧方式を当てた集計でも40,018件すべてが期限に間に合いました。旧試験で打ち切りにより何件が除外されたかは不明です。 |
| ホスト負荷 | 旧試験は一部時間帯に同一ホストで他の負荷試験と重なっていました。APIの `docker stats` CPUピークは旧試験133.07%、今回69.70%（1コアを100%）。今回のWindows全体の記録上ピークは52%。条件差は観測しましたが、旧72%のうちホスト負荷に起因する件数は特定できません。 |

リソース採取102点、キュー採取182点。PostgreSQL、FastAPI、Nginx、CaddyのCPUピークは27.42%、69.70%、7.37%、10.56%。メモリの最大表示値は113.20、58.57、4.92、60.00 MiB。DB接続は採取用を含め最大14、ロック待ちのセッションは瞬間最大5、未取得ロック最大6。デッドロック、OOM、コンテナの再起動は0。アプリのプールは累計162回待機、合計3,351msで、サンプル時点の待機中リクエストは最大0でした。今回の試験で修正を要する実行時の不具合は再現しませんでした。 [CPU・メモリ・DB時系列](evidence/sustained-30-resources.jsonl)・[配信キュー時系列](evidence/sustained-30-delivery.jsonl)

#### 再測定方法

隔離用Composeに一時オーバーライドを追加し、`backend/tests/observe_delivery_queues.py` を読み取り専用でコンテナの `/perf/observe_delivery_queues.py` にマウントします。`PYTHONPATH=/app` を指定し、元のUvicornオプションを維持して、ASGIの指定を `observe_delivery_queues:app --app-dir /perf` に変更します。観測用のHTTPルートは追加していません。この入口は隔離用Composeだけで使用します。

上記の負荷コマンドを `--clients 30 --duration 1800 --timeline <応答時系列.jsonl>` で単独実行します。2秒の観測結果に加え、同じ実行で以前の観測窓でも間に合った件数を数えます。遅延の分位は開始から30秒単位、`DELIVERY_SAMPLE` は10秒単位で記録します。DockerのCPU・メモリと、PostgreSQLの接続・ロック待ち・デッドロックを約15秒ごとに採取します。コミットに含める証跡は集計済みの数値です。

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

### Caddy の残存指摘（2026-12-08 再調査）

公式の最新安定版は v2.11.9。試験コンテナの `caddy build-info` は `go-jose/v3 v3.0.5`、`go-jose/v4 v4.1.6`、`smallstep/certificates v0.30.2`、`x/net v0.60.0` を確認。実環境については提供済みのVPS記録が v2.11.9 と `admin off`、Let's Encrypt の短期証明書発行、Nginx へのリバースプロキシを示します。現在の稼働イメージのダイジェスト、実際にロードされた全設定、プラグインは現地での再確認が必要です。 [Caddy 安定版](https://github.com/caddyserver/caddy/releases/latest)

| 指摘 | 修正状況 | 既知の利用経路と判断 |
| --- | --- | --- |
| CVE-2026-116587 | go-jose v3 の修正版なし。v4 は4.1.6から修正済みで、公開最新版は4.1.9。Smallstepのv4移行はマージ済み。Smallstepの最新安定版 v0.30.2 は移行前 | 影響対象は外部から渡されるJWKの解析。Caddyの `acme_server` は Smallstep のACMEサーバーハンドラーを受信経路に接続します。試験用設定は `tls internal`、本番設定例は Let's Encrypt に接続するACME発行クライアント。両方を `caddy adapt` した結果、組み込みACMEサーバーや独自JWK認証への受信経路は構成されていません。提供済みのVPS記録も同じ種類の構成です。 |
| CVE-2026-78661 | `golang.org/x/net/html` は x/net 0.62.0から修正済み。公開最新版は0.63.0 | HTMLパーサーに信頼できないHTMLを渡す経路が条件。`caddy adapt` の結果は `reverse_proxy` と、例の `headers`、TLS発行モジュールです。テンプレート処理や追加のHTML処理モジュールはロードされず、当該パーサーへの外部入力経路は確認できませんでした。TLSやHTTP/2の利用だけで影響対象とは判定しません。 |

設定に基づく到達可能性の評価です。試験設定の管理APIは無効で、公開はホストのループバックのみ。本番では既設の設定全体で `admin off`、組み込みACMEサーバー、外部JWK受付、独自のHTML解析ハンドラーの有無を読み取り専用で確認し、利用が必要な解析機能はアクセス制限と入力サイズ制限を設けます。パッケージ検出は残し、実VPSでの影響は未確定のままとします。 [Go JOSEの公式情報](https://github.com/go-jose/go-jose/security/advisories/GHSA-mgcc-cww5-fp2q)・[Smallstepの修正](https://github.com/smallstep/certificates/pull/2848)・[Goの公式情報](https://pkg.go.dev/vuln/GO-2026-6860)・[ACMEサーバー機能](https://caddyserver.com/docs/caddyfile/directives/acme_server)・[リバースプロキシ](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)

Caddy 開発ブランチの確認時コミット `23ef0d17ecbf79da414e48e2918886d4d1356d34` は Smallstep の v4移行を含む疑似バージョン、go-jose/v4 4.1.9、x/net 0.62.0 を指定しています。この状態を含む安定版、または保守元が修正を確認したビルドが候補です。採用前にはイメージの `caddy build-info` と依存診断を確認し、隔離環境で HTTPS/WSS と証明書発行・更新を検証してから本番変更の承認を得ます。 [Caddy開発版の依存](https://github.com/caddyserver/caddy/blob/23ef0d17ecbf79da414e48e2918886d4d1356d34/go.mod)

### 独立診断の起動確認（2026-12-08 再調査）

対象は `524259d1bd10f7dcee0e81b33639122a79f45146` から `dba04d3c30534758f630078144b390a05401d217` のPR差分です。元リポジトリは、権限付きの読み取りで非 bare、非 shallow、HEADと対象2コミットの解決を確認。デスクトップの起動ツールはそのディレクトリにも `Review changes requires a non-bare Git worktree with a resolvable HEAD.` を返し、スキャンIDを発行しませんでした。既定のシェル実行権限でも元ディレクトリへのアクセスが拒否されました。起動ツール内部の実行環境や失敗原因は未確定です。

公式CLI 0.12.1は計測用の作業中ファイルがあるチェックアウトでコミット差分を拒否しました。通常のクリーンクローンでは同じbase/headの `--dry-run` が成功。その後、既存のChatGPT認証で読み取り専用の独立診断を起動し、preflightで126ファイルを列挙しました（スキャン `6a4c6cda-38e1-4eb6-b88c-a4675e61c9f1`）。Codex Execはローカルセッションの作成時に `app runtime provisioning service is unavailable; refusing helper fallback` で終了しました。診断結果は未取得です。Daybreak は未付与で、GitHub での既存依頼も専用の診断結果を返していません。ワークスペース設定は変更していません。 [CLIの起動条件](https://learn.chatgpt.com/docs/security/cli)・[GitHub Security Reviewの利用条件](https://learn.chatgpt.com/docs/security/security-review)

Ubuntu WSL2のLinuxサンドボックスを使う経路も試行しました。既存のCodexログインを確認し、臨時のNodeとクリーンクローンから同じ126ファイルを列挙しました（スキャン `00478120-7f7a-4b99-be40-5e755e888dc3`）。公式CLIが保存済みのChatGPTセッションを更新できず、診断前に停止しました。独立診断は **Blocked**。現在のWSL認証の再ログイン、または管理者によるWindowsサンドボックスの復旧後に再実行できます。 [CodexのWSL手順](https://learn.chatgpt.com/docs/windows/wsl)・[Windowsサンドボックス](https://learn.chatgpt.com/docs/windows/windows-sandbox)

## 本番前の残件

本番判断は保留。実VPSのCaddy実構成・安定修正版の確認、公開IP証明書と更新、実データ抽出と切替、現場ネットワークのレイテンシ、iOS Safari と Android Chrome の実端末、旧版との同条件負荷、業務側が決める集計定義は残件です。専用の独立セキュリティレビューは Blocked。承認手順は [移行と切り戻し](migration.md) を参照。

## Windowsでのリリース候補再検証（2026-12-08）

取得SHAは `84b94334b491eda187be12567b615a55ecd67799`。確認したコード・テストのSHAは `5816822f37e43e5c2c396418188f4a2544c20d0a`。検証報告を含む最終コミットとCIは [Draft PR #25](https://github.com/nakakohta/okiari/pull/25) で確認できる。

| 状態 | 検証 |
| --- | --- |
| Pass | Docker Desktop 4.102.0で隔離構成の初回起動・候補更新、データ保持、PostgreSQL 17.12、Migration完了、静的ビルドと型検査、フロント回帰20件、実DBありのバックエンド54件（スキップ0件） |
| Pass | テストCAでTLS、ChromiumでPC・スマートフォン寸法、WSS、IME、プレビュー失効と再接続、4ロールと2店舗の通常操作、無効アカウント、個人情報の応答回帰。 [動的確認](security/dast-report.md) |
| Pass | ZAP 2.17.1で修正前後に各69件を受動診断。CSPのMedium指摘を修正し、最終候補はHigh・Medium 0件。試験CaddyのHSTSなしはLowとして記録。 |
| Pass | 合成データ移行、既存のバックアップスクリプト、別Volumeへ暗号化復元、データ照合、復元後の新規ログイン |
| Pass | 専用の試験DBでmigrationチェックサム不一致を拒否。元ファイルで再適用が成功。DB停止でreadinessが503になり、再起動後は200に復帰。 |
| Pass | 30人・120秒で指定受信側のプレビュー観測率100%、p95 114.33 ms、保存p95 272.38 ms。既存の30人・30分の継続負荷結果も参照。 |
| Fail | 50人の追加負荷は2回の試行で未達。プレビュー観測率21.67%と34.41%。DBプールの待ちと配信キュー上限到達を確認。 |
| Fail | Caddy v2.11.9のHigh 2件。依存パッケージの検出を確認し、隔離設定・本番設定例の静的な適用範囲と現在の本番構成を個別に評価中。 [監査結果](security/security-review.md) |
| Blocked | Daybreakによる独立診断・独立再レビュー、実VPSの事前確認および本番移行承認 |
| Not run | 能動DAST、4GB実VPSの負荷・公開IP TLS、iOS/Android実端末、実データ切替、同条件の旧版負荷比較 |

測定手順、イメージと診断ツールの識別情報、性能の集計は [Windows検証の証跡](evidence/windows-rc-2026-12-08.md) を参照する。
