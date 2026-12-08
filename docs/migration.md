# 初回データ移行と切り戻し

## 承認前に確認すること

旧DBと照合したカタログには public 23テーブルと11移行履歴があります。Gitの旧DB履歴は9 SQL。初期ユーザー・業務定義2件がなく、直近3件のバージョン名も異なります。2026-12-08 のカタログに基づいて標準 DDL を作成。旧 `board_live_fields` は未確定プレビューのため対象外。保存済みのセル、業務履歴、論理削除、役割、監査とスナップショットは移行対象です。旧EdgeとSupabase版のコードは `legacy/supabase` を参照してください。

実接続先のデータ抽出・書き込みを承認後、旧DBに読み取り専用でアクセスする専用資格を発行します。`LEGACY_SOURCE_URL` は TLS 検証付きの直接接続、パスワードは組織管理の libpq パスワードファイルから供給します。転送対象は認証情報を含むため暗号化された作業領域で作成し、権限を限定します。旧DBへの書き込みを止めてから最終バンドルと旧バックアップを作成してください。

## 抽出・照合

抽出担当者の管理端末に `uv` と候補SHAのソースを用意し、旧DBの正規ホストと信頼するCA、専用の読み取り資格を設定します。`/private/okiari-bundle` は新規のパスです。`PGPASSFILE` は管理端末上で `0600`。対象の切替責任者が旧環境の書き込み凍結とバックアップを確認してから実行します。

```sh
export LEGACY_SOURCE_URL='postgresql://readonly@実DBの正規ホスト名/対象DB?sslrootcert=/private/old-db-ca.pem'
export PGPASSFILE=/private/legacy-pgpass
cd backend
uv run --frozen python -m app.legacy_migration export /private/okiari-bundle --approved-live-export
```

抽出CLIは証明書とホスト名を検証するTLS接続を必須にします。エクスポート元のサービス資格・CAは組織の保管経路から取得します。移行束は暗号化された経路で担当者に渡し、ファイル群を `0600`、バンドルを `0700` でDB担当のホスト上に保管します。 [PostgreSQLのTLS接続オプション](https://www.postgresql.org/docs/17/libpq-connect.html)

インポート担当者は[デプロイ手順](deployment.md)の固定SHAと本番用の別プロジェクトを使用し、公開プロキシを接続する前に新規Volumeを準備します。以下はリポジトリのルートで実行します。バンドル作成者のUIDで読み取り専用マウントを使用し、Composeの環境が指定するDDL所有者で空DBを検証・移行します。

```sh
# COMPOSE_PROJECT_NAME と OKIARI_ENV_FILE は承認済み本番候補の専用設定。
export OKIARI_IMAGE_TAG="$OKIARI_DEPLOY_SHA"
target=(docker compose -p "$COMPOSE_PROJECT_NAME" --env-file "$OKIARI_ENV_FILE" -f docker-compose.prod.yml)
"${target[@]}" build db migrate
"${target[@]}" up -d --wait db
"${target[@]}" run --rm --no-deps migrate python -m app.manage migrate
"${target[@]}" run --rm --no-deps --user "$(id -u):$(id -g)" \
    -v /private/okiari-bundle:/transfer:ro migrate python -m app.legacy_migration verify /transfer
"${target[@]}" run --rm --no-deps --user "$(id -u):$(id -g)" \
    -v /private/okiari-bundle:/transfer:ro migrate python -m app.legacy_migration import /transfer
```

対象DBをシードせずにスキーマだけ作成します。旧DBに合わせて新規DBを ICU `en-US` で初期化し、タイムゾーンはUTCにします。verify は全 COPY、外部キー、CHECK、順序、件数、列、ハッシュ照合の後、すべてロールバックします。照合ロケールとプロバイダーの一致を必須とし、ICU バージョンの差は結果に表示します。import は同一バンドルの再実行時に、データを再挿入せずに同一性を確認します。シーケンスは旧DBの次IDと最大IDを照合し、トランザクション内で再開位置を設定します。行ハッシュやコピー内容は公開しません。UUID、論理削除、監査、作業日集計を旧版と照合し、管理者・リーダー・サブリーダー・閲覧者で各業務のスモークを行います。集計定義の現場判断は [要件対応](requirements.md) を確認してください。

旧Authでプロフィールが存在しないIDはログイン資格を付けずUUIDのみ保持します。互換形式の、プロフィールとメールアドレスが一致する確認済み・利用可能なパスワードのみを引き継ぎます。初回ログイン時に安全に再ハッシュします。要リセット数を確認し、変更前に対象本人へ連絡する作業計画を立てます。

## 本番の切り替えと復旧

1. 業務時間外に旧環境への書き込みを停止。旧DB、前回稼働SHA、Caddy設定、旧サービスへの復帰手段を保全します。
2. 最終バンドルで新DBを作成し、上記の照合と復元試験を確認します。HTTPS・WSS・ログイン・全4ボードを確認し、人間の承認後に書き込みを再開します。
3. 新DBへの書き込み開始前の失敗は、旧版の経路を復帰し書き込み凍結を解除します。開始後は両環境の書き込みを止め、両DBを保全し、差分を責任者と照合して復旧先を決定します。単純に旧環境へ戻すと新データが失われます。
4. 旧Edgeのアクセス状況と実際の利用者を組織内で確認し、旧Supabase停止は別の承認と保持期間を経て実施します。

## 切り替えの判定と記録

1. 業務停止前に、別環境での復元、実データ移行リハーサル、リセット対象者の件数、現行環境へ戻す経路を確認する。業務責任者、実施担当者、承認者、停止時間帯、確認用端末を記録する。
2. 停止を現場と確認し、旧環境の書き込みを凍結する。暗号化済みバックアップの復元確認、最終抽出、verify、importの順で行う。旧・新それぞれの対象を記録し、UUID・制約・件数・データ照合結果と必要なパスワード再設定件数を、閲覧を制限した場所に保存する。
3. 新環境でログイン、4ロール、全4ボード、従来報告とJST集計、HTTPS・WSSとヘルスチェックを確認する。業務責任者と運用担当者の承認を記録し、公開経路の切替と書き込み再開を実施する。開始時刻と最初の確定書き込みを記録し、現場の成功率、5xx、WSS再接続、DB接続・負荷を監視する。
4. 受入不合格またはデータ照合の差分があれば書き込み停止を維持する。新側の確定書き込み開始後は両系統の書き込みを止め、両DBと監査記録を保全して差分を特定する。責任者が復旧先と差分の適用方法を承認し、影響レコードを照合してから再開する。

Windowsの隔離検証では合成データのみで旧形式の移行、暗号化バックアップ、別Volumeでの復元、新規ログイン、業務データの照合を確認した。実データの抽出、旧環境の停止、公開経路の切替には個別の承認を要する。 [隔離検証の証跡](evidence/windows-rc-2026-12-08.md)

チームは承認済み候補のSHAとイメージを固定し、実データの移行リハーサルで23対象の照合、UUID、役割・店舗割当、論理削除、監査、スナップショット、集計日付を確認する。復元先で旧セッションが0件、新規ログインと4ロール・全4ボードが正常であることを確認する。書き込み開始後は両側の差分を保全し、データ保持と復旧先を責任者が決定する。 [試験報告](test-report.md)・[本番事前確認](deployment.md#本番の読み取り専用事前確認)
