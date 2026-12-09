# okiari

移行の再開位置は [PLANS.md](PLANS.md)、安全性の基準は [SECURITY.md](SECURITY.md) を参照する。Vue の外観、店舗権限、業務ロック、IME入力、同一セルの並行編集を維持する。旧報告・集計と共同編集で権限や定義が異なる場合は、既存の許可を調べて判断を記録する。

- `npm ci`、`npm run build`、`npm run test:realtime` をリポジトリのルートから実行する。
- バックエンドは `backend` で `uv run --frozen python -m unittest discover -s tests` を実行する。
- DB結合試験は専用の合成データを使い、[検証記録](docs/test-report.md) に結果を残す。
- 実データ・接続情報・認証情報・ダンプをGitに入れない。mainマージ、本番書き込み、切替、旧サービス廃止は承認を待つ。
