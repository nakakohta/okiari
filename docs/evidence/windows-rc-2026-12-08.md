# Windowsでのリリース候補検証証跡

2026-12-08 JST。取得SHA `84b94334b491eda187be12567b615a55ecd67799`、コード・テストの最終候補SHA `5816822f37e43e5c2c396418188f4a2544c20d0a`。前回の実装SHAは `0219b03ce7d8584dc418f48904f48d27bc78cfb0`、保全ブランチの先端は `524259d1bd10f7dcee0e81b33639122a79f45146`。

## 環境とイメージ

Windows NT 10.0.26300.0、WSL2、8論理CPU、ホストメモリ7600 MiB、Docker VM上のメモリ約3.54 GiB。Docker Desktop 4.102.0、Engine 29.10.1、Compose 5.8.1。Node 22.18.0、npm 10.9.3、Windows Python 3.13.5、コンテナPython 3.13.18、uv 0.11.7。

| 稼働サービス | 版・役割 | ローカルイメージID |
| --- | --- | --- |
| DB | PostgreSQL 17.12 | `sha256:271ed1b7fcbd58381d61fc2218d103a0a7064f1e72e1871a0ac064dd754e39ce` |
| API・migration | 候補バックエンド | `sha256:5461b027746b1dcc3d9aa2be4f50c6a14596f7d6d356d1a490006e38cc0e2ad2` |
| SPA | Nginx 1.30.8 | `sha256:5a43e195e74977b2f76c74da5442ff797e3e796fcd6e070c325654dadd1cb40f` |
| 試験TLS | Caddy 2.11.9 | `sha256:984ab65c4f118c341d7fc0c0e83eba23a154d14e736154644399c5bfd7f87067` |

本番・試験のCompose定義を重ね、隔離プロジェクトに専用のVolume、ネットワーク、秘密を作成した。イメージは隔離タグで識別した。Nginxは127.0.0.1:18080、Caddyは127.0.0.1:18443、APIとDBにホスト公開ポートはない。初回起動と候補更新でmigrationが終了コード0。更新後に5件の合成補充依頼が保持された。

## 実行した確認

| コマンド・照合 | 結果 |
| --- | --- |
| `git fetch --no-tags origin`（対象ブランチを指定）、`git ls-remote`（対象・旧版・PR #25 head） | 取得時に対象ブランチとPRのSHAが一致。旧版は保全基準と一致。 |
| `docker compose config --quiet`、`up -d --build --wait`、候補更新で `up -d --no-build --wait` | ループバックの公開、DBとAPIのreadiness、migration完了、データ保持を確認。設定には旧APIキーが不要。 |
| `npm ci`、`npm run build`、`npm run test:realtime` | ビルド・型検査 Pass。20件、失敗とスキップ0。 |
| `python -m unittest discover -s tests`（ロック済み追加試験依存、非公開の専用PostgreSQL） | 基準53件、候補54件。失敗・スキップ0。migrationの二重適用、合成データ移行と、修正後の応答契約を含む。 |
| `uvx --with playwright==1.65.3 python backend/tests/browser_smoke.py --password-file <合成パスワードファイル> --output <隔離パス>` | ChromeデスクトップとPixel 7寸法の画面・共同編集が通過。修正後の再接続・再取得は1標本216 ms。フード食数のバー幅40%と4割表示を追加確認。 |
| 試験CA指定のPython SSLとHTTP、4ロールの応答確認 | ホスト名、HTTPS、主要ヘッダー、未認証・無効の拒否と2店舗割当を確認。 |
| ZAP 2.17.1 `zap.sh -cmd -autorun <受動プラン.yaml>`（隔離ネットワーク無効、HAR再送無効） | 各69件を使用。CSP Mediumは修正後0。最終候補はLow 1種類、Informational 3種類。 [ZAP証跡](../security/dast-report.md) |
| `bash scripts/backup.sh`、`bash scripts/restore.sh`、age v1.4.0 | 141,379バイトの暗号化バックアップを別プロジェクト・別Volumeに復元。照合7項目一致、旧セッション残数0、新規管理者ログインと4ボード・補充依頼の読み取りを確認。 |
| `npm audit`（ルート）、`npm --prefix frontend audit --package-lock-only` | 2系統とも既知指摘0。 |
| `uvx bandit==1.9.4 -r app -ll -ii`、`uv export --locked` と `uvx pip-audit==2.10.1` | 基準Python 2,909行・候補2,908行の指定閾値以上0件。Pythonロックの既知指摘0件。 |
| Gitleaks 8.30.1 `git --redact=100`、`dir --redact=100`（Gitツリー）、`git --staged --redact=100` | 基準と保全ブランチの67コミットで旧テンプレートのpublishable形式2件。基準スナップショットと修正のステージ差分は0件。 |
| Trivy 0.77.0 `image --skip-db-update --skip-java-db-update --offline-scan --scanners vuln --input <tar>` | DB・API・Nginxの基準と候補イメージは0検出。Caddyは High 2、Medium 7、重大度未分類1。 |
| `caddy version`、`caddy build-info`、`caddy adapt` | 試験CaddyにGo JOSE v3.0.5、v4.1.6、Smallstep v0.30.2、x/net v0.60.0。試験設定のハンドラーは `reverse_proxy`、本番設定例は `reverse_proxy` と `headers`。 |
| 隔離したmigrationのチェックサム不一致とDB停止・起動 | 変更した試験ファイルを拒否し、正規ファイルで再適用が成功。DB停止中の `/health` は200、`/ready` は503。再起動後は両方200。 |

依存スキャンは取得したDBを使用し、イメージアーカイブをネットワークなしのコンテナで処理した。実データ、資格情報、Cookie、ハッシュ、証明書の秘密鍵、合成データのコピーは公開証跡に含めない。

## 短時間負荷

観測窓2秒、入力間隔1.1秒の既存プローブを使い、1試行120秒、30人と50人を順に実行した。稼働コンテナの合計上限は4 vCPUと3 GiB。性能を測定したSHAは `bb5ffe12323a73ce5bb0da7c06429b407f8511d1`。後続変更はNginxのCSP、重複した画面スタイル、ブラウザ試験の確認項目であり、配信、DB、LWWの実行コードは変更していない。

| 条件 | 試行数 | 指定受信者の観測率 | プレビューp95 | 確定応答p95 | WebSocket切断 | HTTP 503 | 意図しない確定値 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 30人・Pass | 2,615 | 100% | 114.33 ms | 272.38 ms | 0 | 0 | 0 |
| 50人・Fail | 2,944 | 21.67% | 639.36 ms | 573.83 ms | 50 | 14 | 0 |
| 50人・計測付き再試行・Fail | 3,054 | 34.41% | 608.39 ms | 543.02 ms | 39 | 38 | 0 |

観測率は全入力試行に対する指定受信者の2秒以内の観測数。試行間の競合（55、89、67件）は通常の競合として扱った。再試行ではDBプールの待ち41、クライアント配信キューの最大深度32と満杯40回、DBロック取得待ちの失敗20件、プールタイムアウト15件を観測した。CPU・メモリとDBの観測ピーク、関連カウンター、遅延分布は [負荷集計JSON](windows-rc-load-2026-12-08.json) に記録した。50人条件ではプール・ロック待ちと配信キュー詰まりを確認し、各要因の寄与や現地再現性は未確定。

```sh
python -m tests.load_live_collaboration run <隔離fixture.json> --ca <試験CA> --clients 30 --duration 120
python -m tests.load_live_collaboration run <隔離fixture.json> --ca <試験CA> --clients 50 --duration 120
```

再試行は同じ候補バックエンドに `backend/tests/observe_delivery_queues.py` を読み取り専用で追加し、既存Uvicornと同じ制限で起動した。完了後に通常の起動へ復帰した。30人・30分は [過去の継続負荷の証跡](sustained-30-summary.json) を参照。初期API応答と変更通知は記録済みで、確定値の描画遅延・再同期p95は実VPSと実端末で測定する。
