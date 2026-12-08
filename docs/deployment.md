# 本番構築と日常運用

現用構成に合わせ、Caddy コンテナはホストネットワーク、Nginx は 127.0.0.1:8080 のみ公開します。Caddy の Volumes `okiari_caddy_data` と `okiari_caddy_config` を引き継ぎます。既存機と新規 VM の両方で Caddy がホストネットワークであることを確認します。新設時の設定例は [Caddyfile](../infra/Caddyfile.example)。公開IPは環境値から供給します。Compose の API、DB、Vite ポートをホストへ公開せず、ホストの SSH・UFW は担当者が管理します。Caddy が上書きした転送ヘッダーを Nginx が後段に転送し、FastAPI が信頼するプロキシは Web ネットワーク内の Nginx 固定IPです。同じサブネットを別プロジェクトが使用している場合は、両方の Compose 変数を調整します。

`PUBLIC_ORIGINS` に公開 HTTPS URL、`DB_OWNER_PASSWORD_FILE` と `DB_APP_PASSWORD_FILE` に異なる限定アクセスのファイルを設定します。Linuxではホストのバックアップ対象外または暗号化された箇所に置き、UID 10001の移行・API コンテナが必要なファイルのみ読めるようにホストの所有権・ACLを設定します。標準 Compose の secrets はホストファイルそのものを暗号化しません。DB用Volumeの準備後、旧データがある場合は [移行手順](migration.md)。新規インストールのみ `migrate` の後に `python -m app.manage seed` を実行し、組織の初期管理者を発行します。

担当者が承認されたフルSHAを checkout してから `bash deploy-rental-server.sh --existing-proxy <SHA>` を実行します。ビルドを先に実行し、DBの readiness、移行成功、APIの readiness を順に確認します。前バージョンと DB の組み合わせは更新前にバックアップで保全します。`docker compose down -v` はデータ削除を伴います。更新が失敗した場合は稼働SHAと DB の互換性を確認し、移行後の新規書き込みを保全してから復旧先を決めます。

運用者は Caddy の TLS 有効期限と更新失敗、HTTP 5xx と WS 再接続率、DB 空き容量、プール待ち、ホスト使用メモリを監視してください。もう一つのブラウザでログイン・認可・同期を確認し、端末時刻や証明書の信頼チェーン、IPv4/IPv6、公開ポートを現場で確認します。社内外ネットワークからの実測を [検証記録](test-report.md) に残します。障害時は現場へ周知し、代替報告に受付IDと時刻を付けてから復旧時に重複を照合します。

Dockerfile の固定済み OS 修正は、公開された更新バージョンと検証済みダイジェストに合わせて更新します。ビルド・診断・隔離試験を実行し、ビルド済みイメージのダイジェストを採用SHAと一緒に記録します。試験用の Caddy ビルドは既存本番 Caddy と別管理です。既存ホストネットワークで採用する場合はポート80/443の bind 権限と既存 Volume の所有権・復元を確認します。

更新前と初回切替前は暗号化した全DBバックアップを作成します。`bash scripts/backup.sh /private/backup.pgdump.age /private/age-recipients`。別ホストまたは別の隔離 Compose プロジェクトで `bash scripts/restore.sh /private/backup.pgdump.age /private/age-id okiari_restore_check` を実行し、ユーザー、資格情報、店舗割当、マスター、作業表と監査の照合・ログインを確認します。バックアップ先、検証周期、RPO/RTO、保持と廃棄期間は組織運用として決定します。GitHub権限、SSH、VPS契約、更新窓口、バックアップ鍵と担当責任を卒業前に組織へ移管します。
