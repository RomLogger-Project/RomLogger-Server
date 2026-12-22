# M3.1 計測変更の直接配送 台帳（#154）

指示書：[2026-12-22_M3_1_direct_plan_delivery.md](../instructions/2026-12-22_M3_1_direct_plan_delivery.md)／基準：main `bfb6eae`／ブランチ：`sprint/m3-1-direct-plan-delivery`

## 1. 段階別の状態

| 段階 | 状態 |
| --- | --- |
| MCP から直接要求できる | 実装済み（本番は未反映） |
| 本番反映 | 未（所有者の承認待ち） |
| 端末の登録・許可 | 0台（登録済みの端末はすべて失効済み） |
| 端末の適用・観測 | 合成端末のみ確認。実端末・実車は未確認 |
| 音声アプリでの実機確認 | 未確認 |

## 2. 変更前後

| | 変更前 | 変更後 |
| --- | --- | --- |
| AI から | 下書きまで | `apply_measurement_plan` 1回で配送待ちまで |
| 人の操作 | 計画ごとに12桁を入力して承認し、端末へ発行 | なし（端末の許可は最初の1回） |
| 検証 | 項目・単位・上限 | 左に加え、K-Line の容量と周期の混在。理由と直し方を返す |
| Web | 下書き → 承認 → 発行 | 「この内容で計測を変更する」1回。従来の経路も残す |
| 履歴 | 承認者 | 要求者と「自動受付・人の承認なし」 |

migration なし（`0010` のまま）。端末との通信契約（wire v1／OpenAPI）も変更なし。

## 3. 設計の要点

- **DB 権限**：`romlogger_mcp` に、計画の有効化に要る最小の権限を追加した（`v1_approval_scopes`・`v1_plan_decisions`・`v1_command_requests` の INSERT、`v1_tasks.state`・`v1_command_requests.status/updated_at` の列 UPDATE、`v1_devices` の4列の SELECT）。端末の許可、取消の解除、期限や命令内容の変更、トークンハッシュの閲覧はできない。
- **権限**：新しい役割やスコープは作らず、`planner` と `plan.draft` を使う。**すでに `planner` を持つ利用者は、反映後に実際の計測変更を要求できるようになる。**
- **途中の変更は置き換えない**：端末が取得・適用中なら断る。配送待ちだけなら新しい要求で置き換える。
- **容量の見積もり**：[measurement_plan_v1 §0](../interfaces/measurement_plan_v1.md)。Android と同じ式で、実測ではない。

## 4. 端末側への影響（他リポジトリは変更していない）

- Android（main `27e8a42` で確認）：受け取る形式は同じ。遠隔変更の許可は端末側で最長60分のため、長い走行では端末での許可し直しが要る。Server からは延ばせない。受領を 409 で断っても適用へ進む件は #150 のまま。
- Windows：409 の後に結果を報告しない件（#150）のため、取消の時機によっては `resolve-unknown` が要る。

## 5. 独立レビュー

対象 `078c29a`。P0・P1 なし。

| 指摘 | 対応 |
| --- | --- |
| P2 取得の応答が通信断で失われ、30秒以内に取り直せないと「不明」になり、`resolve-unknown` まで次の変更を断る（以前からある動作） | 記録のみ。安全側で正しいが、走行中には直せない。自動回復には端末との取り決めの変更が要るため後続。運用手順に追記 |
| P3 手動承認で置き換えられた配送待ちが「端末を待っている」と表示される | 修正（どちらの経路でも `cancelled` にする） |
| P3 低すぎる周期を受け付ける | 修正（`RATE_TOO_LOW`） |
| P3 容量と DB 権限の説明が不正確 | 修正 |

## 6. 確認結果

| 項目 | 結果 |
| --- | --- |
| `tests/test_product_v1*.py` | PASS（ローカル、PostgreSQL 16） |
| 製品 MCP（OAuth 模擬 IdP） | PASS（ローカル） |
| 受入（MCP の1回の要求 → 合成端末の適用 → 観測確認の通し、DB 権限を含む） | PASS（ローカル） |
| Web 単体・型検査・画面試験（計測計画、PC／モバイル） | PASS（ローカル） |
| CI | PR のチェック欄を参照 |
| 実端末・実車・実測の容量・音声アプリ | NOT RUN |

## 7. 本番反映で行うこと（未実施・要承認）

1. `db_roles apply` で MCP の権限を追加（`db-setup` が実行。migration なし）。
2. `api-v1`・`admin-api`・`product-mcp`・`web` を更新。`ROMLOGGER_PLAN_DELIVERY=true` は維持し、`product-mcp` にも渡る。
3. ChatGPT／Claude の接続でツール一覧を更新し、`apply_measurement_plan` が見えることを確かめる。

止め方は `ROMLOGGER_PLAN_DELIVERY=false`（[運用手順](../ops/plan_delivery.md)）。戻すときは旧イメージと、旧版の `db_roles apply`。DB は戻さない。
