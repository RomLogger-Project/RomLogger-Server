# M3 常設配送 台帳（#151）

| 項目 | 内容 |
| --- | --- |
| 指示書 | [2026-12-22_M3_production_delivery.md](../instructions/2026-12-22_M3_production_delivery.md)（`instructions/m3-production-delivery` @ `a9ae024`） |
| 基準 | main `98c9f87`（#147） |
| 範囲 | 読み取り項目・周期の計画配送だけ。実車・実端末・本番は未操作 |
| 運用手順 | [plan_delivery.md](../ops/plan_delivery.md) |

## 1. 調べて分かったこと

| 項目 | 結果 | 対応 |
| --- | --- | --- |
| 有効にすると開く命令 | `apply_measurement_plan` と `suspend_ai_changes` だけ。後者を作る画面・API・CLI はない | そのまま |
| 実測が合成扱いになるか | ならない。`synthetic` は記録の `source_kind` だけで決まる | 既存の `simulated` を「配送許可」として再利用。migration なし |
| 本番の配送設定 | Compose に `false` 固定。一時 override だけが有効化の手段 | `ROMLOGGER_PLAN_DELIVERY`（既定 OFF）を追加 |
| Web の承認→発行 | 既存画面で可能。ただし admin-api に配送フラグが渡らず、有効でも「無効」と表示される | 同じ設定を admin-api にも渡す。文言を修正 |
| 端末が15分以内に取りに来ない場合 | 期限切れが「配送待ち」のまま残り、同じ計画を再発行できなかった | 期限切れとして表示し、再発行可能に |
| #150 取消し後の受領 | 再現。取消し・期限切れ・置換え・許可解除・配送停止の後でも `received` が 200 だった | 受領時に再確認して 409 |

## 2. 残る境界（今回直さない）

- Android は受領報告の 409 にかかわらず適用へ進む。取得後の取消しは Server だけでは止められない（Android 側の対応が必要）。
- Windows 版は 409 で止まるが、止めたことを報告しないため `resolve-unknown` が要る。
- 端末の配送許可と「不明」の終結は CLI のみ。どちらも計画の変更ごとには不要。
- 本番の車両・端末・権限の紐付け、実端末での適用、実観測、10秒目標は未確認。

## 3. 試験

| 試験 | 結果 |
| --- | --- |
| `tests/test_product_v1*.py`（PG16、`test_product_v1_m3_production_delivery.py` 12件を含む） | PASS 304件（ローカル） |
| Web フロント単体・型検査 | PASS 115件（ローカル） |
| 下書き→承認→発行→claim→適用報告→観測（管理 API と合成端末） | PASS（`test_web_approval_to_mock_delivery_ack_and_status` ほか） |
| CI | PR を参照 |
| 実端末・実車・本番 | NOT RUN |

## 4. 段階ごとの状態

| 段階 | 状態 |
| --- | --- |
| 実装 | 済（Draft PR） |
| 本番 ON | 未（所有者の承認待ち） |
| 対象端末の許可 | 未 |
| 承認・発行 | 未 |
| 端末適用 | 未確認 |
| 実観測 | 未確認 |
