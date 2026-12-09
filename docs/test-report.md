# 移行検証記録

## ドリンク補充表の表示回帰（2026-12-09 JST）

`47a14f1` でドリンク用の `DTable` がコメントアウトされ、PR #23 経由で取り込まれた。店舗の表示条件と並び順を維持し、店舗ごとにドリンク補充表と消耗品補充表を表示する。

隔離した PostgreSQL 17.12 で、通常の `seed` はロール4件とボード4件を作成し、店舗と商品は登録しないことを確認した。`seed --demo` は店舗16件のうち `ドリンク売店` だけを `drink_refill_visible = true`、`drink_refill_sort_order = 1` にする。店舗マスターSQL `003_insert_initial_master_data.sql` の単独適用では、全16店舗の表示フラグと順序が既定値の `false` と `NULL` になる。店舗を個別登録する新規運用では、補充ページに載せる店舗の表示フラグと順序を明示する。本番DB内の設定値は運用環境で確認する。

実行結果は `npm run build` 成功、`npm run test:realtime` 20件成功、隔離実DBで `uv run --frozen python -m unittest discover -s tests` 68件成功。Chromeのデスクトップ表示と Pixel 7 エミュレーションで、追加したブラウザ回帰が旧版ではドリンク表の欠落で失敗し、修正版では成功した。両表の表示、モバイルでの横スクロール、行追加、入力後の自動保存と再読込、列ロックと解除、行削除の他端末への反映、IMEプレビューと再接続後の同期を確認した。

合成アカウントでは、管理者の削除操作、リーダーのロック操作、担当サブリーダーのモバイルでの編集と閲覧者への同期、閲覧者の編集不可、未割当ユーザーへの店舗非表示を確認した。表示対象の店舗順、無効店舗とフード売店の除外も確認した。残る8画面はPCとモバイル表示で主要な表またはフォームを点検し、同様の欠落は見つからなかった。物理スマートフォンと本番環境での受入確認は未実施。

隔離 Compose でフロントエンドだけの切り戻しと再更新を行った。両方で `/api/ready` が200を返し、DBとAPIのコンテナID、店舗・ロール・ユーザー・ドリンク補充行・セッション・適用済みマイグレーションの照合結果が一致した。

## 最終セキュリティ確認とデプロイリハーサル（2026-12-09 JST）

対象は `72d0b430f935ffd9bbb169a53f8e619e18593b56`。独立静的再レビューでローカル運用の指摘を修正済み。実PostgreSQLの全68件、GitHubのフロント型検証・本番ビルド・回帰20件、Chromeの8画面とWSS・IME・再同期、4ロールの通常HTTPS69件を確認した。旧版からの更新、互換性のある旧アプリへの切り戻し、候補への再更新、初回起動、資格情報・移行失敗時の旧版保持、暗号化復元、DB再起動が **Pass**。 [リハーサルの証跡](evidence/deployment-rehearsal-2026-12-09.md)

稼働時のHTTP・WSS実装、SQL、配信ファイル、Nginx設定、Caddy・PostgreSQLバイナリを前回候補と照合し、既存の30人・30分 **Pass** を適用した。50人追加条件のプレビュー遅延 **Fail** は残存リスク。新規の負荷試験は実施していない。

外部非公開・合成データでの隔離デプロイの準備は **Pass**。認証済み能動DASTは **Not run**。実VPS構成と公開TLS、実データ移行、チームの実環境受入は **Team pending**。CaddyのHigh 2件が残っているため本番リリースは **Blocked**。 [監査結果](security/security-review.md)・[チーム手順](deployment.md)

隔離デプロイ用の実行時SHAのpush・PRの両方で CI が成功した。 [push CI](https://github.com/nakakohta/okiari/actions/runs/48166495395)・[PR CI](https://github.com/nakakohta/okiari/actions/runs/48166513062)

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

## 性能改善中の反復試験と最終受入（2026-12-09 JST）

開発中は変更箇所の回帰と30人・120秒で通常条件を確認し、50人・120秒で改善幅とボトルネックを比較する。長時間でだけ発生する問題は途中でも継続負荷で調査する。性能改善の収束後、固定した最終候補に対して30人・30分以上と50人の追加負荷を実施する。通常条件・追加負荷とも同じ基準で評価する。指定受信者の2秒観測窓、操作の正常競合、HTTP失敗、切断、確定値の照合、ブラウザ描画と再同期を区別する。 [受入条件](requirements.md)・[再開手順](postgresql-release-handoff.md)

`bb8d1bf` で開始した途中段階の30人・30分試験は、新方針に沿って約6分で合成負荷の生成だけを停止した。停止後、隔離Composeのバックエンドは標準の起動構成へ戻り、readinessが復帰した。部分的なリソース・キューの採取を診断に用いる。この実行には最終の応答分位と確定値照合がなく、継続負荷の合否には算入しない。

### 修正前後の比較

同じWindowsホスト、隔離Composeと合成fixtureを使用。4 vCPU・サービス合計3 GiB、Uvicorn 1ワーカー、DBプール上限12、プローブの編集間隔1.1秒。2ボードへ約1対2に分散し、3回に1回は同じ行を選ぶ。古い合格記録は90秒で、同じ実行環境・同時プロセスを復元できない。現行の50人・120秒の修正前後で比べる。過去の成功SHAから再現基準SHAまで、実行時の差分は報告の応答項目とNginxのCSP。認可・DB・共同編集のコアに差分はない。観測を再現した4段階は試験順に同じ合成データを再利用した。 [過去の成功記録](evidence/load-observed-50.json)・[計測集計](evidence/postgresql-performance-2026-12-09.json)

| 実装と負荷 | 観測数 / 試行数 | プレビュー / 保存 p95 | WS切断 / HTTP 503 | 状態 |
| --- | ---: | ---: | ---: | --- |
| `380f564` 初回50人 | 16 / 2,792（0.57%） | 805.91 / 333.33ms | 50 / 23 | Fail |
| `380f564` worker計測付き50人 | 34 / 2,901（1.17%） | 667.07 / 284.00ms | 50 / 24 | Fail |
| DB終了処理を分離した50人 | 839 / 3,106（27.01%） | 664.01 / 573.50ms | 42 / 0 | Fail |
| 配信認可を共有した中間版50人 | 1,911 / 3,361（56.86%） | 829.35 / 595.80ms | 28 / 0 | Fail |
| `67f70ba` 50人 | 1,668 / 3,329（50.11%） | 471.92 / 586.34ms | 30 / 0 | Fail |
| `bb8d1bf` 50人 | 2,710 / 3,531（76.75%） | 466.19 / 489.47ms | 19 / 0 | Fail |
| `bb8d1bf` 30人 | 2,625 / 2,625（100%） | 105.18 / 259.73ms | 0 / 0 | Pass |
| `bb8d1bf` 詳細計測付き50人 | 2,521 / 3,177（79.35%） | 704.70 / 634.75ms | 16 / 0 | Fail |
| `bef043d` 30人 | 2,638 / 2,638（100%） | 103.77 / 250.98ms | 0 / 0 | Pass |
| `bef043d` 50人 | 2,665 / 3,230（82.51%） | 571.60 / 603.21ms | 13 / 0 | Fail |
| 配信接続を確保した30人 | 2,624 / 2,624（100%） | 119.46 / 254.81ms | 0 / 0 | Pass |
| 配信接続を確保した50人 | 2,831 / 2,831（100%） | 688.34 / 819.73ms | 0 / 0 | Fail |
| ロック取得位置を変更した30人 | 2,628 / 2,628（100%） | 104.03 / 249.78ms | 0 / 0 | Pass |
| ロック取得位置を変更した50人 | 2,763 / 2,763（100%） | 749.75 / 874.63ms | 0 / 0 | Fail |

修正前にDB終了処理が共通workerで最大3,993.52ms待機し、実処理は最大30.04ms。接続を返せないまま再認可と操作がプールを待ち、タイムアウトとHTTP 503につながった。4スレッドの専用実行キューに分離すると終了処理の待機は最大18.05ms、HTTP 503、ロック取得失敗、プールタイムアウトは0件になった。

修正後の残存問題は開始直後の配信詰まり。`bb8d1bf` の詳細計測ではWS送信自体は最大11.96msで、100ms超は95,985回中0。共有認可待ちは最大824.12ms、クライアントキュー待ちは最大2,034.60ms。4,703回の共有認可確認のうち629回、95,998件のキュー取り出しのうち3,083件が100msを超えた。認可とDBプール側の待ちを主因として調べ、固定したキュー上限や待機時間、期限を維持する。すべての短時間試行で意図しない確定値は0件。

`bef043d` ではセッション・プロフィール・ロールを1回のDB照会に統合し、必要な場合だけ従来どおりの条件式で最終操作時刻を更新した。実DB試験66件はすべて成功。追加計測の50人では共有認可の最大待ち252.46ms、送信は最大18.61ms。一般DBプール待ち4,112回・合計150,564msとキュー満杯39回が残った。

接続総上限12のうち1接続を配信認可に割り当てた50人試験では、認可用の接続待ち0件、共有認可の最大99.17ms、配信キュー満杯0件。指定受信者のプレビューと26対象フィールドの確定値を照合した。一般枠は11接続で、全員が接続を維持したこの試験では一般側に5,487回・計945,549msのプール待機が残った。ボードロックの取得を同じ編集ワーカーに移した試行は、50人のプレビューp95が688.34msから749.75msへ悪化したため採用しなかった。

最終性能試験の対象は `0612dfc53b54f5091457c6e14498bed69aa275ec`。認証のDB照会の統合と配信認可の専用接続を採用し、一般側と配信側の上限合計、配信認可の期限、権限とLWW、キュー上限、送信タイムアウト、合格基準を維持した。実PostgreSQL回帰は66件成功。計測対象のバックエンドはイメージID `sha256:dc50795aa29b4c910993d996b8442b8ebdd9874b39731e486c221cc1da8be01f`、config digest `sha256:cb0ceb2ea6f0b43ac713113ab703d2a9d6a311be4119782f9d524ec165624da0`。配信キューの観測モジュールは試験時だけ読み取り専用でマウントした。 [性能の集計と時系列](evidence/postgresql-performance-2026-12-09.json)

### 最終候補の30人・30分

**Pass。** 39,390操作すべて成功。正常なLWW競合596件を含み、指定受信者は2秒以内に39,390件すべてのプレビューを観測した。プレビューp95 112.07ms、保存p95 260.41ms、初期API p95 705.03ms、確定通知の合図p95 103.97ms。30秒区間ごとのプレビューp95は最大225.80ms。WebSocket切断、HTTPエラー、DBロック失敗、プールタイムアウト、26対象フィールドの確定値不整合はいずれも0件。

資源採取161点、配信採取181点。PostgreSQL、API、Nginx、CaddyのCPUピークは1コアを100%として27.61%、109.23%、12.08%、20.86%。DB接続は採取側を除き最大13、アドバイザリロック待ちは最大5、デッドロック0。グローバル配信キュー6/256、クライアントキュー7/32、満杯0。一般DBプール待ちは62回、計2,182ms。配信専用枠は30,982回の取得で待ち0。DockerのDB書き込み累積表示は769MBから1.21GBに増えた。 [30秒ごとの応答とリソース時系列](evidence/postgresql-performance-2026-12-09.json)

### 最終候補の50人・120秒

**Fail（追加負荷）**。プレビュー2,753件をすべて2秒以内に観測し、切断、HTTPエラー、意図しない確定値は0件。正常なLWW競合103件を含む全操作が成功。プレビューp95 768.57msは基準300msを超過し、保存p95 896.62msは基準内。初期API p95 706.45ms、通知の合図p95 700.78ms。

グローバルとクライアントのキュー深度は最大9、満杯0。送信処理は最大31.82msで、一般DBプール待ち5,350回・計1,036,107ms、アドバイザリロック待ち最大10。配信専用枠は1,864回の取得で待ち0。初期の再現2回では50接続切断と23・24件のHTTP 503があった。最終候補は配信の欠落と保存エラーを改善した。50人条件では編集の一般DB接続とロック待ちにより、ライブ表示の余裕が少ない。 [50人の証跡](evidence/postgresql-performance-2026-12-09.json)

合成セッション50件の配信認可を単独で照会した `EXPLAIN (ANALYZE, BUFFERS)` は計画23.754ms、実行4.544ms、共有バッファヒット283、ディスク読み出し0。Bitmap Index Scan、Index Scan、Memoizeと小さい関係の走査を確認した。これはDB内の単独計測。負荷時の接続取得・アドバイザリロック・worker待ちは前掲の別測定に含まれる。

### 回帰とCI

| 検証 | 結果 |
| --- | --- |
| Linuxコンテナ・合成PostgreSQL 17.12 | **Pass**。マイグレーションの二重適用と実DBを含む66件、スキップ0件。同時編集の順序・別フィールド、偽のクライアント時刻に依存しない順序、権限変更とWebSocket配信、期限・失効、補充ロック、移行時の23データ対象、UUID・論理削除・シーケンス、破損時のロールバック。 |
| GitHub Actions（実行時候補SHA） | **Pass**。push と PR が成功。Vueの本番ビルド・型検証、リアルタイム回帰20件、PostgreSQL回帰66件。ルートのnpm監査0件、固定Python依存の既知の指摘0件、BanditのMedium以上0件。 [push](https://github.com/nakakohta/okiari/actions/runs/48097183781)・[PR](https://github.com/nakakohta/okiari/actions/runs/48097201924) |
| Chrome・Playwright 1.65.3 | **Pass**。PC表示とスマートフォン寸法、各8画面、WSS、IMEとプレビュー失効、切断中の入力保持、再接続時の新旧確定値競合、フード食数バーとCSPを確認。追加負荷のない2つのブラウザコンテキストでドリンク補充画面を各20回測り、初期表示p95 200.61ms、確定値表示p95 362.07ms、再同期p95 539.16ms。確定値測定では受信側のプレビューだけを除外し、入力から保存で確定した値を描画した時点まで測定。30人・50人のHTTP/WebSocketプローブではブラウザ描画を未測定。 |
| HTTPS、4ロール、受動診断 | **Pass**。試験CAとホスト名検証、69件の合成HTTPS操作、CSPとヘッダー、認可による許可・拒否。オフラインZAPのHigh・Medium 0件、Low 1種類、Informational 3種類。 [動的確認](security/dast-report.md) |
| 合成データ移行・暗号化復元 | **Pass**。age v1.4.0で2,151,704バイトの暗号化バックアップを作成し、別Composeプロジェクト・別Volumeへ復元。8集計一致、復元セッション0件、実行時権限再付与後の新規ログイン、全4ボードと補充依頼の読み取りを確認。 |
| 固定SHAのデプロイ・DB復旧 | **Pass**。別の隔離プロジェクトで `deploy-rental-server.sh --existing-proxy 0612dfc53b54f5091457c6e14498bed69aa275ec`、ローカル `/api/ready` 成功。別の合成試験DBでchecksum不一致を拒否し、元ファイルで再適用に成功。試験スタックのDB停止中はHTTPSの `/health` 200と `/ready` 503。再起動で `/ready` 200に復帰。 |

チームには実環境受入用の候補、証跡、復旧手順を引き継げる。本番リリースは **Blocked**。CaddyのHigh 2件、Medium 7件、重大度未分類1件を記録し、実VPSの検証と承認は **Team pending**。能動診断と攻撃の再現は **Not run**。 [監査結果](security/security-review.md)・[チームの受入項目](deployment.md#本番の読み取り専用事前確認)
