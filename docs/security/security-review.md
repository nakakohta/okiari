# PostgreSQL版セキュリティレビュー

## デプロイ候補の最終判定（2026-12-09 JST）

隔離デプロイ用の実行時SHAは `72d0b430f935ffd9bbb169a53f8e619e18593b56`。別レビュアーが運用経路の修正を再確認し、同一プロジェクトで担当者1人が順次作業する運用の範囲で、未解決の追加アプリケーションHigh・Mediumは確認されなかった。既存のCaddy依存指摘と実VPSの到達可能性は別途判定した。 [実DB・ブラウザ・復旧の結果](../evidence/deployment-rehearsal-2026-12-09.md)

| 確認事項 | 修正・再確認 |
| --- | --- |
| 更新時のDBと資格情報 | 既存DBを保持し、現行アプリ用資格を事前に照合して、マイグレーションを1回実行する。移行成功後にAPIとNginxを更新し、localhostのreadinessと稼働イメージを検証する。資格違いの更新では旧APIを保持した。既存Volumeだけが残る場合に処理を止める。 |
| 移行履歴と旧データの運搬 | DBの適用履歴を候補のマイグレーションと照合し、未知の履歴、欠番、checksumの相違を拒否する。旧DB抽出CLIはCAとホスト名の検証済みTLS接続を必須とする。アクセス検証は合成環境・回帰試験で実施。 |
| バックアップと復元の境界 | バックアップの永続業務データを保持し、アプリセッションと編集レシートを除外する。暗号文の完全性を確認してから復元先DBを作り、同一Volume・同一プロジェクトへの復元を拒否する。確認済みの別ホスト由来は運用者が明示する。 |
| API・SPA・WebSocket | 4ロール、店舗範囲、セッション失効、業務ロック、入力と競合、エラー応答を実DB試験とブラウザ操作で確認。合成HTTP 69件のオフラインZAP受動診断でHigh・Medium 0件。認証済み能動DASTと攻撃再現は **Not run**。 [診断のカバレッジ](dast-report.md#デプロイ候補の最終確認) |

候補の稼働イメージに対するTrivy再診断はFastAPI、Nginx、PostgreSQLが各0件。Caddy 2.11.9はHigh 2、Medium 7、重大度未分類1。最終候補の作業ツリーに対するGitleaksは0件。Caddyの最新公式安定版は引き続き2.11.9で、Highの2件を解消する安定イメージは確認できなかった。リポジトリ内設定の到達経路については下記の依存別評価を適用する。 [イメージIDと再診断](../evidence/deployment-rehearsal-2026-12-09.md#照合したコンテナ)・[Caddyの最新安定版](https://github.com/caddyserver/caddy/releases/latest)

安定修正版が公開されたら、稼働予定のバイナリと追加モジュールを照合し、再スキャン、TLSの発行・更新、HTTPS・WSS、転送ヘッダーを再検証する。独自ビルドを検討する場合は、Go JOSE v3を取り除けることを含めて、両方のHighを解消した依存ツリーと再現可能なビルドの確認が必要。別のTLS終端構成を採用する場合はチームの設計承認、対応する証明書の発行・更新、鍵保護、HTTPS・WSSと運用の再受入が必要。現候補に適用する緩和は、合成データ、ループバック、担当者のSSHトンネルでの隔離に限定する。

| 判定 | 状態 |
| --- | --- |
| ローカルセキュリティ検証 | 実施範囲は確認済み。認証済み能動DASTが未実施のため、要求範囲全体は未完了。 |
| 技術的なデプロイ可能性 | **Pass**。独立したローカルComposeで初回、更新、復元、復旧と互換版への切り戻しを確認。 |
| VPSへの隔離デプロイ準備 | **Pass**。合成データと非公開経路で、チームが容量・ポートを確認した場合。実VPS受入は **Team pending**。 |
| セキュリティゲート | **Blocked**。CaddyのHigh 2が未解決。Mediumを残す場合は人間の承認が必要。 |
| 本番リリース | **Blocked**。上記に加えてVPS・実データ・切り替えの承認が必要。 |

## これまでの確認記録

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

## Caddy安定版と残存依存の再評価（2026-12-09 JST）

リポジトリの試験設定は内部CAとNginxへのリバースプロキシを使用。本番設定例は公開IP用のACMEクライアント、HSTS、Nginxへのリバースプロキシを使用する。公式の最新安定リリースは2.11.9。次の修正済み安定イメージが出た時点で、依存モジュールの実バイナリ、TLS・転送ヘッダー・WSS、ブラウザと性能を確認する。開発ブランチやスキャナー除外は採用していない。[Caddy公式リリース](https://github.com/caddyserver/caddy/releases/latest)・[隔離設定](../../infra/Caddyfile.test)・[本番設定例](../../infra/Caddyfile.example)

| 検出 | 依存と修正状況 | リポジトリ内の経路評価 |
| --- | --- | --- |
| High CVE-2026-116587、Medium CVE-2026-116585・CVE-2026-116586 | Go JOSE v3.0.5。v3修正なし。v4系列の修正下限は順に4.1.6、4.1.5、4.1.5。 | 現行設定に利用者からJWK、JWEまたはJOSE JSONを受け取る経路や組み込みACMEサーバーはない。本番設定例のACMEクライアントは固定CAを信頼する。Highは未解決。 [High](https://github.com/go-jose/go-jose/security/advisories/GHSA-mgcc-cww5-fp2q)・[Medium 116585](https://github.com/go-jose/go-jose/security/advisories/GHSA-4w3g-jfj2-cw2q)・[Medium 116586](https://github.com/go-jose/go-jose/security/advisories/GHSA-vvm8-gf78-28g4) |
| High CVE-2026-78661、Medium CVE-2026-97045 | `golang.org/x/net` v0.60.0。両方ともv0.62.0で修正。 | 現行ハンドラーはリバースプロキシとヘッダー設定。利用者のHTMLを `x/net/html` で解析・再描画するハンドラーは確認できない。Highは未解決。 [High](https://pkg.go.dev/vuln/GO-2026-6860)・[Medium](https://pkg.go.dev/vuln/GO-2026-6866) |
| Medium CVE-2026-128085（3モジュール） | SDK・trace v1.46.0、SDK log v0.22.0。3モジュールとも修正下限1.47.0。 | 両設定にトレースハンドラーや外部からテレメトリを取り込む経路はない。 [メンテナーの勧告](https://github.com/open-telemetry/opentelemetry-go/security/advisories/GHSA-q7gw-24fr-5p69)・[SDK log安定版](https://github.com/open-telemetry/opentelemetry-go/releases/tag/sdk/log/v1.47.0) |
| Medium CVE-2026-97054 | Go標準ライブラリ1.27.3。既知の修正は1.26.11と1.27.4。 | 問題の前提はHTTP/1の対象ハンドラーがリクエスト本文を制限しながらレスポンスヘッダーを並行処理すること。`request_body` は未構成。標準ライブラリに含まれるため通常のHTTP利用だけから除外できず、バイナリ更新待ち。 [Go公式勧告](https://pkg.go.dev/vuln/GO-2026-6859) |
| 重大度未分類 GO-2026-5932 | `golang.org/x/crypto` v0.57.0。Go脆弱性DBは旧OpenPGPパッケージで全バージョンの未修正範囲も報告している。 | 両設定とアプリの経路にOpenPGP入力はない。スキャナーの暫定修正バージョンだけでは解消判定しない。 [Go公式勧告](https://pkg.go.dev/vuln/GO-2026-5932) |

実VPSでは稼働中のCaddy実ファイルとビルド情報、ロード済みCaddy設定と追加モジュール、公開TLSをチームが照合する。Highの残存を解消し、残すMediumは人間が承認するまで、セキュリティゲートは **Blocked**。

## 修正後の独立再レビュー（2026-12-09 JST）

実装とは別の読み取り専用コンテキストで、現行ソースと `380f564` からの差分を比較。初回は店舗変更の境界、一時パスワード有効期限、補充行作成時のロック、在庫への副作用、接続認証待ちと個人情報の応答範囲を確認した。`67f70ba` の再レビューで、データ付き新規バッチの認可に古い状態を使い得る点と、再認可が安定しない場合に報告画面の再取得通知が欠落する点を指摘した。

同じ独立レビュアーが実行時コード `bb8d1bf8a3fcf3125de0f348548ad4335d0f9159` を再確認した。追加の High / Medium は見つからなかった。店舗範囲付き通知とプレビューはDBからバッチごとに新しく認可し、認可が安定しない場合は再接続時に再取得する。確認済みの待機フレームに再利用できる認可は照会開始時から最大100msかつセッション期限内。失効通知の実環境での伝播時間と、送信済みフレームがネットワーク経由で到着する時刻は静的レビューの範囲外。過負荷時や失効通知リスナーの再接続時は失敗を閉じる方向で扱う。 [配信設計](../realtime.md)

最終候補 `0612dfc53b54f5091457c6e14498bed69aa275ec` の独立静的レビューでも、追加の High / Medium は確認されなかった。セッション・プロフィール照会の統合は失効・期限・ロール判定と応答項目を維持。専用配信接続の終了競合が一般側へフォールバックしないことと、候補に試行中のボードロック変更が含まれないことを確認した。Caddyの既知の依存指摘、実環境の到達性、強制終了時の挙動はこの再レビューの判定対象外。

| 確認範囲 | 検証経路 |
| --- | --- |
| 認証・セッション | パスワード期限・有効状態、試行制限、CookieとOrigin、失効時の再認可、WS認証待ちの制限をソースと回帰で確認する。 |
| 認可・業務 | 4ロール、店舗の元・先、報告と共同編集の異なる許可、親子関係、ロック、LWW、在庫、役割・個人情報の最小応答を確認する。 |
| 入力とブラウザ | Pydanticとパラメータ化DB、代表画面のCSP・キャッシュ・API文書非公開、ローカルCAとWSS、正常操作の受動診断を照合する。 |
| データ・運用 | DBロールのDDL分離、監査・論理削除、冪等移行、秘密ファイル、暗号化復元、読み取り権限のCIとイメージ監査を確認する。 |

Daybreak はアクセス未付与。独立ソースレビューは実施済み。能動診断と攻撃再現は **Not run**、VPS上の稼働構成や現場回線での検証は **Team pending**。 [動的確認の範囲](dast-report.md)・[試験報告](../test-report.md)

## 最終候補の依存・構成・受動診断の再確認

- Trivy 0.77.0で脆弱性DBを2026-12-08 22:05 JST更新版へ更新した。ローカル最終イメージ4つを照合し、FastAPI `dc50795aa29b`、Nginx `5a43e195e749`、PostgreSQL `271ed1b7fcbd` は全重大度0件。Caddy `984ab65c4f11` は High 2、Medium 7、重大度未分類1で前回と一致。調査済みの公式安定版と次の採用条件は上表を参照。
- 稼働テストCaddyのビルド情報と構成を確認。両設定で管理API無効。テスト構成のハンドラーはリバースプロキシ、本番設定例にはヘッダー処理が加わり、証明書発行者はそれぞれ内部CAとACMEクライアント。実VPSにロードされた設定の照合はチーム担当。
- ルートと `frontend` の npm 監査0件、固定Python依存はpip-audit 2.10.1で0件、Bandit 1.9.4はMedium以上0件。Gitleaks 8.30.1で固定候補の作業ツリーを照合し0件。 [固定候補PRのCI](https://github.com/nakakohta/okiari/actions/runs/48097201924)
- ZAP 2.17.1の受動診断は合成HTTP 69件、High・Medium 0件。LowのHSTS指摘の判断は試験用設定と実VPSで区別する。 [受動診断結果](dast-report.md)
