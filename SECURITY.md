# セキュリティ方針

対象はブラウザ、Caddy/Nginx、FastAPI のHTTPとWebSocket、アプリ用PostgreSQLロール、DDL・移行・復元の手順。詳細は [脅威モデル](docs/security/threat-model.md) を参照。報告は組織の非公開経路で行い、認証情報や実データを含めない。

認証回避、権限外の店舗データ・プレビューへのアクセス、確定値の意図しない破壊、重大度 High/Critical はリリース判定を止める。公開接続のないPostgreSQLにも、権限分離とパラメータ化を要求する。動作検証は合成データの隔離環境に限定する。
