# 動的セキュリティ確認

2026-12-08 JST。対象は専用Dockerプロジェクト `okiari-rc-84b9433` の `https://localhost:18443`。テストCAをローカルクライアントへ個別指定し、個人データを含まない合成アカウントを使用した。CaddyとNginxの公開バインドはループバックのみ。DB・APIにホスト公開ポートはない。

| 項目 | 結果 | 範囲 |
| --- | --- | --- |
| HTTPSと応答の受動確認 | Pass | Python SSLで試験CAとホスト名を検証。SPAとAPI readinessは200、未認証のプロフィールは401、API docsとOpenAPIは404。代表応答でCSP、フレーム、権限、キャッシュ、参照元、MIMEのヘッダーを確認。 |
| 合成アカウントの通常経路 | Pass | 4ロールのログイン、Cookie属性、2店舗の報告一覧、報告の書き込み権限、管理API、4ボードの読み取り、ログアウトを確認。無効アカウントはログイン拒否。 |
| SPAとWebSocket | Pass | ChromiumでPC表示とスマートフォン寸法を確認。管理者で8画面へ遷移し、WSS接続、同じセルの入力中プレビュー、期限切れ、確定、オフライン復帰を確認。ブラウザ試験の内部CAは試験設定で許容し、別途CAを検証した。 |
| 個人情報の応答 | Pass | 修正後の実DB回帰で、業務報告に含まれる担当者項目を確認。 |
| ZAPによる受動診断 | Pass（修正後） | 修正前と候補で各69件をオフライン診断。MediumのCSP指摘は修正後に消失。High/Criticalは検出0。Low 1種類とInformational 3種類を確認。 |
| ZAP能動診断、認証済み自動スキャン、悪用再現 | Not run | 通常操作の回帰と受動確認を実施範囲とした。 |
| 実VPS、iOS/Android実端末、現場回線 | Not run | 現地受入と実VPSの許可後の構成確認が必要。 |

Playwright 1.65.3と既存のブラウザ・負荷ツールを使用した。対象の入力をlocalhostのHTTPS URLに限定し、ブラウザはオリジン外HTTP/WSSをブロックする。性能クライアントは環境変数由来のHTTP・WSプロキシを使わない。確認コマンドとイメージの参照は [検証証跡](../evidence/windows-rc-2026-12-08.md) に記録した。

## ZAPの再診断

ZAP 2.17.1の公式安定イメージ `sha256:d0fa70b1d435b883ed66ab97f8b50a5406dc75e9fbaeef80a8884293c8f9437c` を使用。無認証のSPA・静的アセット・ヘルスチェック、4ロールのログイン・通常のGET・ログアウト、無効アカウントの拒否を収集した。HARの認証値を伏せ、オートメーション設定には `passiveScan-config`、HARの `import`（`sendRequests: false`）、`passiveScan-wait`、`report` を指定。ZAPコンテナは `--network none` で実行した。両回とも終了コード0。 [ZAPのHARインポート仕様](https://www.zaproxy.org/docs/desktop/addons/import-export/automation/)

| 指摘 | 修正後の状態 |
| --- | --- |
| Medium 10055・CSPのインラインスタイル許可 | 修正前5件。Nginxの `style-src` を同一オリジンに限定し、フード食数のスタイルと共同編集をブラウザで確認。修正後0件。 |
| Low 10035・HSTSヘッダーなし | 5件。試験用Caddy設定の応答。リポジトリの本番設定例にHSTSを確認し、実VPSの公開HTTPSで確認する。 |
| Informational 10109、10015、10112 | SPA検出5件、キャッシュの確認5件、セッション応答の検出2件。レスポンスの `Cache-Control: private, no-store` とCookie属性を個別に確認した。 |

ZAPの対象は収集したHTTP応答。WebSocketの配信そのものは既存ブラウザ・実DB回帰で確認した。

## 最終候補の回帰（2026-12-09 JST）

実行時候補 `0612dfc53b54f5091457c6e14498bed69aa275ec`。試験CAを信頼する専用クライアントで、無認証のSPA・静的ファイル・readiness、4ロールでのログイン、プロフィール・全4ボード・報告・各マスターの通常取得、管理APIの許可または拒否、ログアウト、無効アカウントのログイン拒否を含む69件を収集した。HARの認証値とログイン入力は記録対象から除外した。

ZAP 2.17.1を `--network none` と `sendRequests: false` で実行。受動診断は終了コード0。High・Mediumは0件、Lowは隔離CaddyでHSTSがないという指摘1種類・5応答。InformationalはSPA確認5応答、キャッシュ確認4応答、セッション管理確認2応答。ChromiumのPC・スマートフォン寸法の8画面とWSSの正常な共同編集、IMEと再接続は別途回帰で確認した。WebSocket心拍とプレビューは受動HARの対象外。認証済み能動DAST・API能動診断と攻撃再現は **Not run**。 [機能試験とカバレッジ](../test-report.md)

## デプロイ候補の最終確認

`72d0b430f935ffd9bbb169a53f8e619e18593b56` の独立プロジェクト（`https://localhost:18449`）で、試験CAで検証した正常な4ロールの認証、全4ボード、報告、マスター、許可・拒否の応答、ログアウト、無効アカウントと非公開経路を含む69件で再実施した。ZAP 2.17.1はHAR読込み時のリクエスト送信とDockerネットワークを無効化し、正常終了。High 0、Medium 0。LowのHSTS 5応答と、Informational 3種（5・4・2応答）は隔離環境の範囲で確認した。通常のWSS、認可の再確認、IME・競合・再同期は実DBまたはChromeで別に確認した。

前回から未実施の認証済み能動DAST、能動API/SPA診断、攻撃再現は **Not run**。受動診断ランナーとローカル環境は動作確認済み。能動項目は今回の実行範囲外であり、そのカバレッジを受動結果や正常・拒否の回帰結果で代用していない。 [ローカルの試験記録](../test-report.md)
