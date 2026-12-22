# 計測変更の結果報告と復旧 v1（S13-F）

端末（Android S13-E）と合わせるための表。**新しい API・状態・DB 変更はない。** 既存の claim／report／reconcile と `result_reason` だけで表す。
正本は [計測計画 v1](measurement_plan_v1.md) と [wire v1](server_agent_wire_v1.md)、試験は `tests/test_product_v1_s13_recovery.py`。確認は隔離 DB と合成端末だけで、実端末・実車は未確認。

## 1. 混同しない3段階

| 段階 | 示すもの | 見る場所（`get_plan_status`） |
| --- | --- | --- |
| 受付 | Server が要求を登録した。端末はまだ知らない | `apply_measurement_plan` の `accepted`、`outcome=waiting_for_device` |
| 適用 | 端末が適用したと報告した（端末の主張） | `stages.application`、`outcome=applied_not_observed` |
| 観測 | 適用後に取得した全項目が、同じ記録の中で Server に届いた | `stages.quality=observed`、`outcome=observed`／`observed_synthetic` |

`verified` は端末側の確認で、観測の確認ではない。

## 2. 受け付ける状態遷移

| Server の現在の状態 | 受け付ける報告 |
| --- | --- |
| `leased` | `received` `rejected` `failed` `expired` `cancelled` `unknown` |
| `received` | `applying` `rejected` `failed` `expired` `cancelled` `unknown` |
| `applying` | `applied_unverified` `failed` `unknown` |
| `applied_unverified` | `verified` `failed` `unknown` |
| `unknown` | すべて（`received` は配送条件を再確認） |
| `rejected` `verified` `failed` `expired` `cancelled` | 同じ状態だけ（記録のみ、状態は不変） |

- 上にない遷移は 409 `COMMAND_STATE_CONFLICT`。報告は保存しない。
- **`applying` の後は `rejected`・`expired`・`cancelled` にできない。** 失敗は `failed`、分からなければ `unknown`。
- 報告は起きた順に送る。命令や要求の期限が過ぎていても受け付ける（`reported_at` は端末で起きた時刻のまま送る）。

## 3. 場面ごとの報告と応答

| 場面 | 端末の報告 | Server の応答と結果 |
| --- | --- | --- |
| 取得（claim）の応答が失われた | なし（端末は命令を知らない） | リース30秒が過ぎた後の **claim か reconcile** で `unknown`。再配送しない。§5 で終結 |
| 受領が断られた | `received` → 409。適用せず `rejected`（例 `receipt_refused_by_server`） | 409 の時点で `unknown`、`rejected` で終結。次の要求を受け付ける |
| 受領の応答が失われた | 適用せず、同じ `received` を再送してから `rejected`（例 `receipt_not_confirmed`） | 再送は 200 `already_recorded`（Server に届いていなければ通常の判定）、`rejected` で終結 |
| 適用前に期限切れ | `received`、`expired` | どちらも 200、`outcome=expired` |
| 適用に失敗し、旧設定へ戻した | `applying`（または `applied_unverified`）の後に `failed` | `outcome=failed`、`quality=not_applicable`。理由は `commands[].result_reason` にそのまま出る |
| 適用に失敗し、旧設定へも戻せない | 同上。理由で区別する | 同上 |
| 新しい構成が Server に未登録 | `applied_unverified` → 422 `UNKNOWN_PROFILE_REVISION`。登録後に**同じ報告**を再送 | 422 では何も記録しない。登録後は 200 |
| 適用中に再起動し、結果が不明 | `unknown`。後で分かれば `failed` か `applied_unverified` を追加 | 分かるまで次の配送を止める |
| 長い圏外の後に報告 | たまった報告を順に送る | 200。期限後でも結果は確定する。計測記録と報告はどちらが先に届いてもよい |
| 同じ報告の再送 | 同じ `report_id`・同じ内容 | 200 `already_recorded`。終結後も同じ。内容が違えば 409 `REPORT_ID_CONFLICT` |

旧設定へ戻したことを表す専用の状態は設けない。`failed` の `result_reason`（1024文字まで）で区別する。Server はこの文字列を解釈せず、そのまま返す。Android S13-E（`7fa096e`）が送る値：

| `result_reason` の末尾 | 端末の計測 |
| --- | --- |
| `;previous_restored` | 切替前の計測に戻った |
| `;restore_skipped:<理由>` | 戻さなかった。ECU 読取は停止 |
| `;restore_failed:<理由>` | 1回試したが戻せなかった。ECU 読取は停止 |

戻した後の構成で取得した値は、失敗した計画の観測に数えない。

## 4. 「新しい変更を受けない」と「過去の結果を報告する」

別の操作として扱う。計画の取消・端末の配送許可の解除・配送スイッチの停止の後も、**受領済みの変更の結果報告は受け付ける**。断るのは新しい受領（`received`）だけ。端末で遠隔変更を OFF にしても、claim を送らずに report だけを送ってよい。

迂回はできない：失効したトークンは 401、別の端末の命令は 404、本文の端末・車両がトークンと違えば 403。再ペアリングすると端末 ID が変わるため、以前の端末の結果は報告できない（端末側の記録に残す）。失効した端末の未完了の変更は、新しい端末への要求を妨げない。

## 5. 手動終結（`resolve-unknown`）と次の要求

- 対象は `unknown` と、期限を過ぎた `received`／`applying`／`applied_unverified`。手順は[運用手順 §4](../ops/plan_delivery.md)。成功にはできず、再実行もしない。
- 終結後に届いた報告は、終結と違う状態なら何度送っても 409 で、何も変わらない。次の変更にも影響しない。端末は 409 を受けたら再送をやめ、手元の記録を残す。**終結後に「実は適用済み」と分かっても、その計画の結果には反映されない**ので、終結の前に端末の実状態を確かめる。

| 前の変更の状態 | 別の内容を要求したとき |
| --- | --- |
| `queued` | 受け付け、前の分を `cancelled` にする |
| `leased` `received` `applying`（期限内） | `change_in_progress` で断る |
| `applied_unverified`（期限内） | 受け付けるが、`verified` か `failed` が届くまで配送しない |
| `unknown`、または `queued` 以外で期限切れ | `device_state_unresolved` で断る。報告か手動終結で解ける |
| 終結済み | 受け付ける |

## 6. 観測の数え方（S13-F で変更した点）

端末の時計で適用報告の時刻以降に取得し、**Server の時計で命令の発行以降に受信**した観測を数える。以前は「適用報告の受信以降」だったため、圏外から戻って計測記録が報告より先に届くと、正しく取れていても `applied_not_observed` のままだった。発行より前に届いていた記録は、端末の時計が進んでいても数えない。

## 7. 端末側（Android）との照合

S13-E（`sprint/s13-android-recovery`、`7fa096e`）は §2〜§4 と一致する。遠隔変更の許可が OFF の間や記録の停止後も、過去の結果だけを送る。構成の登録待ちと通信失敗を分けて数え、必要な構成は先に登録する。

残ること：端末は reconcile が `aligned` のときだけ claim する。取得の応答が失われると `action_required` が続くため、30秒以内の取り直しが起きず、毎回 §5 の手動終結が要る。手元に未完了の記録がなければ claim を送ってよい。Server は同じ命令か「なし」しか返さない。このとき適用前の確認（`server_state_not_aligned`）で拒否しても、`rejected` を報告すれば手動終結は要らない。
