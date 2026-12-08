# 本番構築と日常運用

現用構成に合わせ、Caddy コンテナはホストネットワーク、Nginx は 127.0.0.1:8080 のみ公開します。Caddy の Volumes `okiari_caddy_data` と `okiari_caddy_config` を引き継ぎます。既存機と新規 VM の両方で Caddy がホストネットワークであることを確認します。新設時の設定例は [Caddyfile](../infra/Caddyfile.example)。公開IPは環境値から供給します。Compose の API、DB、Vite ポートをホストへ公開せず、ホストの SSH・UFW は担当者が管理します。Caddy が上書きした転送ヘッダーを Nginx が後段に転送し、FastAPI が信頼するプロキシは Web ネットワーク内の Nginx 固定IPです。同じサブネットを別プロジェクトが使用している場合は、両方の Compose 変数を調整します。

`PUBLIC_ORIGINS` に公開 HTTPS URL、`DB_OWNER_PASSWORD_FILE` と `DB_APP_PASSWORD_FILE` に異なる限定アクセスのファイルを設定します。Linuxではホストのバックアップ対象外または暗号化された箇所に置き、UID 10001の移行・API コンテナが必要なファイルのみ読めるようにホストの所有権・ACLを設定します。標準 Compose の secrets はホストファイルそのものを暗号化しません。DB用Volumeの準備後、旧データがある場合は [移行手順](migration.md)。新規インストールのみ `migrate` の後に `python -m app.manage seed` を実行し、組織の初期管理者を発行します。

担当者が承認されたフルSHAを checkout してから `bash deploy-rental-server.sh --existing-proxy <SHA>` を実行します。ビルドを先に実行し、DBの readiness、移行成功、APIの readiness を順に確認します。前バージョンと DB の組み合わせは更新前にバックアップで保全します。`docker compose down -v` はデータ削除を伴います。更新が失敗した場合は稼働SHAと DB の互換性を確認し、移行後の新規書き込みを保全してから復旧先を決めます。

運用者は Caddy の TLS 有効期限と更新失敗、HTTP 5xx と WS 再接続率、DB 空き容量、プール待ち、ホスト使用メモリを監視してください。もう一つのブラウザでログイン・認可・同期を確認し、端末時刻や証明書の信頼チェーン、IPv4/IPv6、公開ポートを現場で確認します。社内外ネットワークからの実測を [検証記録](test-report.md) に残します。障害時は現場へ周知し、代替報告に受付IDと時刻を付けてから復旧時に重複を照合します。

Dockerfile の固定済み OS 修正は、公開された更新バージョンと検証済みダイジェストに合わせて更新します。ビルド・診断・隔離試験を実行し、ビルド済みイメージのダイジェストを採用SHAと一緒に記録します。試験用の Caddy ビルドは既存本番 Caddy と別管理です。既存ホストネットワークで採用する場合はポート80/443の bind 権限と既存 Volume の所有権・復元を確認します。

更新前と初回切替前は暗号化した全DBバックアップを作成します。`bash scripts/backup.sh /private/backup.pgdump.age /private/age-recipients`。別ホストまたは別の隔離 Compose プロジェクトで `bash scripts/restore.sh /private/backup.pgdump.age /private/age-id okiari_restore_check` を実行し、ユーザー、資格情報、店舗割当、マスター、作業表と監査の照合・ログインを確認します。バックアップ先、検証周期、RPO/RTO、保持と廃棄期間は組織運用として決定します。GitHub権限、SSH、VPS契約、更新窓口、バックアップ鍵と担当責任を卒業前に組織へ移管します。

## 本番の読み取り専用事前確認

本番アクセスの個別承認後、現用版を稼働させたまま、担当者が以下を確認する。採取値は権限を限定した運用記録へ保管する。

```sh
uname -sr
free -h
df -h /
docker version
docker compose version
docker compose ls
docker ps --format '{{.Names}} {{.Image}} {{.Ports}}'
sudo ss -lntup
sudo ufw status verbose
sudo sshd -T | grep -E '^(permitrootlogin|passwordauthentication|pubkeyauthentication|kbdinteractiveauthentication) '
```

1. 既設Caddyのコンテナ名と起動時の設定ファイルを確認し、`caddy version`、`caddy build-info`、`caddy adapt`、イメージのダイジェストからロード構成を照合する。管理API、外部から受け付ける認証・HTML処理ハンドラー、転送元、証明書ボリュームのアクセス権を確認する。
2. 承認済み候補を現用版と異なるComposeプロジェクト、DB Volume、サブネット、Nginxのループバックポート、専用の秘密で起動する。現用Caddyの80/443と証明書Volumeは現用プロジェクトで使い続ける。候補の受入には、別の試験TLS経路を用い、公開経路を変更する際は別承認を得る。
3. 公開前に実端末からHTTPS・WSS、証明書チェーン・IP SAN・更新、4ロールの業務経路、初期表示・保存・他端末への反映・再同期を測定する。SSH/UFWとAPI/DBの公開範囲、4GBホストで旧版と併存できる余力も確認する。
4. [監査結果](security/security-review.md) のHigh、実環境での未確定事項、[実データ移行](migration.md) を確認し、リリース責任者の判定を記録する。

チーム受入で使う通常条件は同時30人。4 GB・4 vCPUの構成、普段の端末と回線で、プレビューp95 300ms以内、観測率99%以上、操作成功率99%以上、保存と他端末確定値反映p95 2秒以内、初期表示と再同期p95 3秒以内、認可違反・意図しない確定値消失0件を確認する。50人は同じ指標で追加負荷の余力を確認する。公開IP TLSの更新条件、プロキシ経路、実Caddyの依存、API/DBの非公開、現用版との併存余力は担当者が実VPSで照合する。 [ローカルの試験記録](test-report.md)
