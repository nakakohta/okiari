# PostgreSQL版リリース候補の引き継ぎ（2026-12-08 JST）

作業を一時中断した。この文書と同じコミットに性能改善、認可修正、回帰テストを保存している。候補のローカル検証は未完了。本番リリースは保留する。[Draft PR #25](https://github.com/nakakohta/okiari/pull/25)

2026-12-09 JSTに再開し、実行時候補を `0612dfc53b54f5091457c6e14498bed69aa275ec` に固定した。この文書の測定表は中断時点の履歴。最新の30人・30分、50人追加負荷と機能・復旧の結果は [試験報告](test-report.md)、Caddyの残存指摘とチームの受入条件は [監査結果](security/security-review.md) を参照する。

## 別のPCでの再開

```sh
git clone --branch codex/postgresql-selfhosted https://github.com/nakakohta/okiari.git okiari-pg
cd okiari-pg
git status --short --branch
git log -1 --oneline
```

既存クローンを使う場合は `git fetch origin` 後、元の作業ツリーから離れたディレクトリに `git worktree add --detach ../okiari-pg origin/codex/postgresql-selfhosted` で確認用のチェックアウトを作成できる。今回の修正前の基準は `380f564bce2722367ebee13efe4c13b0cb952535`。比較用の過去の合格は `dba04d3c30534758f630078144b390a05401d217`。要件定義書 v2.2 と 2026-12-08 の実行依頼は Codex チャットの添付を参照する。[リポジトリの作業ルール](../AGENTS.md)・[要件対応表](requirements.md)・[安全性の基準](../SECURITY.md)

元のPCでは `.release-postgresql` の追加worktreeと Compose プロジェクト `okiari-rc-84b9433` を使用した。合成データ、CA、認証情報、HAR、生ログ、バックアップは Git 管理外。別のPCでは新しい隔離プロジェクト名、合成DBのパスワードと Volume、試験CAを用意する。対象は `https://localhost:18443`、Nginx のホスト側は `127.0.0.1:18080`。バックエンドとDBは Compose 内部に置く。前回は Docker Desktop 4.102.0、Engine 29.10.1、Compose 5.8.1、WSL2、実行サービス合計4 vCPU・3 GiBだった。別PCのホスト・Docker・リソース条件も測定結果に記録する。[合成DB・負荷試験環境の作成手順](test-report.md#性能)

## 中断時に実装済みの変更

- DBトランザクションの終了処理を4スレッドの専用実行キューへ分離。キャンセル時も終了処理を継続し、接続を返却する。
- WebSocket配信認可を既存の100ms以内で共有する。セッション固有の期限と権限変更の世代を配信時にも確認する。接続認可の同時実行と待機に上限を加えた。
- クライアント待ち行列で同じ宛先の再取得通知だけを集約し、滞留時の余分な待機を除いた。各フィールドのプレビューは個別に処理する。
- 一時パスワード期限、リーダー向けプロフィールの項目、店舗変更の元・先双方の権限、補充行の作成時ロック、在庫に関係しない編集時の在庫更新を修正した。既存ロールの判断で要件の確定が必要な点は [脅威モデル](security/threat-model.md) と [要件対応表](requirements.md) を参照する。
- 既存の負荷観測に worker の待機時間・実行時間を追加した。アクセス制御、セッション期限、再取得通知、DB終了処理の回帰テストを追加した。

## 性能の証跡と再開順序

全行で50人・120秒、同じ合成編集プローブ。二つの中間イメージはその時点のワークツリーから作成した。観測率は2秒の窓内の全受信を使い、p95も同じ観測値を使う。旧方式の観測窓の集計は参考値。

| 計測段階 | 2秒以内の観測 | プレビュー / 保存 p95 | WebSocket切断 | HTTP 503 | 状態 |
| --- | ---: | ---: | ---: | ---: | --- |
| 修正前の再現 | 16 / 2,792（0.57%） | 805.91 / 333.33 ms | 50 | 23 | Fail |
| 修正前・worker計測付き | 34 / 2,901（1.17%） | 667.07 / 284.00 ms | 50 | 24 | Fail |
| DB終了処理の分離のみ | 839 / 3,106（27.01%） | 664.01 / 573.50 ms | 42 | 0 | Fail |
| 配信認可の共有を追加した中間版 | 1,911 / 3,361（56.86%） | 829.35 / 595.80 ms | 28 | 0 | Fail |
| 引き継ぎコミット | — | — | — | — | Not run |

修正前は `Transaction.finish` のworker待ち最大3,993.52ms、処理自体の最大30.04msだった。配信認可と終了処理のworker待ちが重なり、DBプール待ち213回、プールエラー30件、ログにロック取得失敗10件とプールタイムアウト13件が出た。終了処理を分離すると、その待ちは最大18.05ms、HTTP 503・ログのロック取得失敗・プールタイムアウトは0件だった。再認可を共有した中間版は `session_policies` が2,681回から894回、クライアントキュー満杯が382回から81回に減った。最後に追加した通知集約と期限・権限世代の修正は計測していない。4回とも意図しない確定値は0件。過去の50人合格時と現行計測の実行条件が完全には揃わず、その差の内訳は未確定。[過去の50人・90秒](evidence/load-observed-50.json)・[過去の30人・30分](evidence/sustained-30-summary.json)

1. 引き継ぎコミットでフロントのビルド・リアルタイム試験と、合成PostgreSQLでバックエンド全件を実行する。DB作成、マイグレーション二重適用、合成データと管理者の準備、実DBテストの環境変数は [CIワークフロー](../.github/workflows/postgresql-ci.yml) に再現可能な手順がある。Windowsホストで開始した試行は中断した。Linuxコンテナまたは CI で全件を確認する。
2. Gitで対象SHAを固定し、隔離用の Compose でビルドする。`docker-compose.prod.yml` に `docker-compose.test.yml` を重ね、合成DBの秘密ファイル、`PUBLIC_ORIGINS=https://localhost:18443`、`APP_PORT=18080`、候補固有の `OKIARI_IMAGE_TAG` を隔離用環境ファイルに指定する。`seed --demo`、負荷専用 fixture と TLS CA の作成コマンドは [試験報告](test-report.md#性能) を用いる。別の負荷試験やスキャンは同時に走らせない。
3. `backend/tests/observe_delivery_queues.py` を試験バックエンドに `/perf/observe_delivery_queues.py` として読み取り専用でマウントする。`PYTHONPATH=/app`、本来のUvicornオプションを使い、ASGI指定だけを `observe_delivery_queues:app --app-dir /perf` にする。`backend` から `uv run --frozen python -m tests.load_live_collaboration run` に合成fixture、`--ca`、`--clients`、`--duration`、`--timeline` を渡す。30人は1,800秒、50人の追加測定は120秒。2秒以内のプレビュー観測率99%以上、プレビューp95 300ms以内、保存p95 2秒以内、意図しない確定値0件を確認する。`DELIVERY_SAMPLE` と約10～15秒ごとの `docker stats`、`pg_stat_activity`・`pg_stat_database` の接続数、ロック待ち、プール、デッドロックの集計を保存する。計測後は通常のバックエンド起動へ戻す。初回API・通知・保存応答の分位と、ブラウザ描画・再同期の計測結果は区別して記録する。

## 再開後の判定項目

| 項目 | 中断時の状態 |
| --- | --- |
| 修正後の通し回帰、4ロール・店舗範囲、Chromium、合成データ移行・別Volumeへのバックアップ復元、DB・migration障害からの復旧 | **Not run**。旧候補の証跡は [試験報告](test-report.md) を参照。 |
| 30人・30分と50人の追加測定 | **Not run**。中間版50人は上表のとおり **Fail**。 |
| 独立ソースレビュー | 基準と中間版を別レビュアーが確認。店舗変更、期限、作成ロック、在庫更新、接続認可、認可共有の鮮度と失効を修正した。引き継ぎコミットの独立再レビューは **Not run**。Daybreak はアクセス未付与。 |
| 依存・イメージ監査と受動診断 | **Not run**。候補で npm / pip / Bandit / Trivy、Caddy依存の High / Medium / Unknown と実際に構成された経路を再確認する。前回の Caddy 2.11.9 は High 2件。候補で通常操作を収集し、外部通信とリクエスト送信を無効にした ZAP 受動診断を再実施する。能動DASTと攻撃再現は **Not run**。[監査結果](security/security-review.md)・[受動診断の手順](security/dast-report.md) |
| GitHub | Draft PR #25 に対応する引き継ぎコミットの CI を確認する。作業中断時点のコードは検証待ち。 |
| 実VPS、実データ、実回線・実端末、本番切替 | **Team pending**。本番リリースは **Blocked**。[デプロイ手順](deployment.md)・[移行手順](migration.md) |
