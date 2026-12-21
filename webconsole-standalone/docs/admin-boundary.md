# 管理機能（W3/W4）との境界と提案

W1/W2 の Web Console は **表示・参照のみ** です。画面に管理操作のボタンは置いていません（「情報・設定」に方針の説明だけがあります）。

## 原則

- Web から製品 DB へは書き込みません（DB ロール `romlogger_web` は SELECT のみで、書込権限があれば起動後に停止します）。
- ペアリングコード発行、端末の登録・失効、計測プロファイル管理、計測計画の承認は、**Server の正式な管理 API** を経由します。Web はそのクライアントになるだけで、業務ルール（承認のハッシュ復唱、期限、監査記録など）は Server 側に置きます。
- ECU 書込み・車両制御・本番データ削除は対象外です。

## 現状（Server main d20e085 のコード調査のみ）

| 操作 | 現在の手段 | Web から使える API |
| --- | --- | --- |
| ペアリングコード発行・状態・取消 | owner 用 CLI `python -m product_v1.enrollment issue/status/revoke`（Server docs/ops/device_enrollment.md） | なし |
| 車両・端末の登録（試験用） | owner 用 CLI `python -m product_v1.admin` | なし |
| 端末の失効 | 調査した範囲では専用 CLI が見当たらない（`v1_devices.revoked_at` を設定する手段は要確認） | なし |
| 計測計画の承認・却下・取消 | CLI（`product_v1/measurement/cli.py`・`approval.py`、内容ハッシュ先頭 12 桁の復唱） | なし |
| MCP 権限付与 | owner 用 CLI | なし（対象外） |

## 提案（別 Issue で最小 API を検討）

1. Server に `/admin/v1/*` の管理 API を追加し、**別のホスト名・別の Access アプリケーション**で保護する（Web 本体と同じ Access でも、管理 API 側で JWT の `email` とロールを再確認する）。
2. 最小の操作：`POST /admin/v1/enrollment-codes`（発行、平文コードは応答 1 回だけ）、`POST /admin/v1/devices/{id}/revoke`、`GET /admin/v1/plans?state=pending`、`POST /admin/v1/plans/{id}/decision`（approve/reject、内容ハッシュ先頭 12 桁の復唱を必須）。
3. すべての操作を Server 側の監査表に記録し、Web は結果を表示するだけにする。CSRF 対策として JSON 本文＋カスタムヘッダー必須、`SameSite=Strict`。
4. Web 側は `src/lib/admin.ts`（未作成）にクライアントを分離し、管理 API の URL が設定されていない場合は管理画面を出さない。

この提案は設計メモであり、今夜は実装していません。Server の変更は別 Issue・別レビューです。
