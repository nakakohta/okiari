# PostgreSQL版セキュリティレビュー

2026-12-08 JST。取得時の対象は `84b94334b491eda187be12567b615a55ecd67799`、最終のローカル検証候補は `5816822f37e43e5c2c396418188f4a2544c20d0a`。公開業務面を維持しながら、認証・店舗範囲・個人情報・データ整合性を優先して確認した。

## 監査の範囲と基準

[OWASP Top 10:2025](https://top10.owasp.org/2025/)・[API Security Top 10:2023](https://owasp.org/API-Security/editions/2023/en/0x11-t10/)・[ASVS 5.0.0](https://asvs.owasp.org/)・[WSTG 安定版4.2](https://owasp.org/www-project-web-security-testing-guide/stable/)を、アクセス制御、認証・セッション、入力、構成、サプライチェーンを点検するために用いた。

| 領域 | 確認内容と証跡 | 残件 |
| --- | --- | --- |
| 認証・アカウント | Argon2idと旧bcryptの再ハッシュ、Cookie属性と期限、Origin、失効、試行回数、最後の管理者、無効アカウントの試験 | 実回線の共用NATでの通常運用を確認 |
| 店舗・ロール | 報告と共同編集の異なる店舗契約、親子関係、ロック、読み取りと編集、4ロールの通常経路、管理API、報告の個人情報 | 全割当・全業務経路の動的網羅と独立再レビュー |
| リアルタイム・DB | 配信前再認可、スコープ付きプレビュー、競合・再接続・クリア・復元、パラメータ化とDB権限 | 現場ネットワークでの再接続、実データの照合 |
| プロキシ・ブラウザ | テストCAによるHTTPS、通常のWSS、応答ヘッダー、APIのデバッグ経路、DB/APIポートの非公開、Caddy設定の静的照合 | 実VPSのTLS・転送元・稼働イメージ |
| ログ・移行・復旧 | 認証入力を伏せるエラー応答、旧データの合成移行、別Volumeへの暗号化復元と新規ログイン | 保守権限の移管、復元周期、RPOとRTOの承認 |
| 依存・Git | npm監査2系統、pip-audit、Bandit、Trivy、Gitleaks、読み取り権限のGitHub Actions | Caddyの残存指摘を解消。最終CIはDraft PRで確認 |

専用のローカルCodex Security Standard記録は基準SHAで起動し、本セッションの単独静的レビューを保存した。独立した監査者によるレビューおよび修正の再レビューは **Blocked**。Daybreak Defense Factoryのアカウント照会は `access=denied`、`localSecurityEnabled=false` を返した。GitHub連携状態は取得できず、追加のコード転送や権限付与は行っていない。クラウド方式は対応ワークスペースと権限を持つGitHub連携が必要で、ローカルCLIのアクセスプログラムは別途確認が必要。 [Codex Securityの公式情報](https://help.openai.com/en/articles/20001107-codex-security)・[Daybreakのアクセス条件](https://help.openai.com/en/articles/20001258-openai-daybreak-trusted-access)

## 修正と未解決の指摘

| 状態 | 重大度 | 内容と根拠 |
| --- | --- | --- |
| Pass | Medium（修正済み） | 報告に付随する担当者情報をIDと表示名に限定した。Vueはメール項目を利用していない。食数、補充依頼・完了、棚卸の作成と店舗閲覧応答を実DBで確認した。修正は `584cd4d5ee8934fe0ce77ebf7a986f2cd15e13b9`。 |
| Pass | Medium（修正済み） | ZAPのCSP指摘はNginxのインラインスタイル許可が原因。ポリシーを制限し、フード食数の数量バーとPC・スマートフォン寸法でのブラウザ回帰を確認した。ZAP再診断の同指摘は0件。修正は `5816822f37e43e5c2c396418188f4a2544c20d0a`。 [受動診断](dast-report.md#zapの再診断) |
| Fail | High | 試験Caddy 2.11.9のGo JOSE v3.0.5にCVE-2026-116587。v3の安定修正版は未確認。隔離設定と本番設定例のハンドラーに組込みACMEサーバーはなく、本番のロード済み設定は未確認。 [上流アドバイザリ](https://github.com/go-jose/go-jose/security/advisories/GHSA-mgcc-cww5-fp2q) |
| Fail | High | 同イメージの `golang.org/x/net` v0.60.0にCVE-2026-78661。修正下限はv0.62.0。両設定で外部入力をHTML解析に渡すハンドラーは確認できず、本番での影響は未確定。 [Go公式アドバイザリ](https://pkg.go.dev/vuln/GO-2026-6860) |
| Open | Medium 7検出 | CVE-2026-116585、CVE-2026-116586、CVE-2026-128085（OpenTelemetryの3モジュール）、CVE-2026-97045、CVE-2026-97054。安定修正版候補の再スキャンと、実Caddyの利用経路の確認を要する。 |
| Open | 重大度未分類1検出 | GO-2026-5932。Go x/cryptoの依存指摘として記録し、上流の安定版と実構成での評価が残る。 |
| 確認待ち | Low | 隔離CaddyにHSTSがないというZAP指摘。本番設定例はHSTSを設定しており、現在の実VPS応答での確認が必要。 |
| 調査済み | 履歴上の検出2件 | 旧テンプレートにあるSupabaseのクライアント配布用publishable形式。値と有効性は外部照会していない。基準の現行Gitツリーの検出は0件。サービスロール鍵等の公開は今回の照合で確認していない。 |

Trivy 0.77.0の脆弱性DBは2026-12-07 22:03 JST更新。PostgreSQL、FastAPI、Nginxの基準イメージと、修正後にビルドしたFastAPI・Nginxイメージは全重大度で0件。Caddyは10検出（High 2、Medium 7、重大度未分類1）で、実バイナリと設定例を [証跡](../evidence/windows-rc-2026-12-08.md) に記録した。Caddyの安定最上位は12月8日確認時点でv2.11.9。修正版の採用後にHTTPS、WSS、転送ヘッダー、証明書の発行と更新を再確認する。 [Caddy公式リリース](https://github.com/caddyserver/caddy/releases/latest)

**本番リリース判定はBlocked。** Highの解消、独立診断・再レビュー、実VPS受入、実データ照合、切替承認が残る。50人の追加負荷で確認したリソース制約は [短時間負荷](../evidence/windows-rc-2026-12-08.md#短時間負荷) に記録した。
