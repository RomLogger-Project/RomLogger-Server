# 記録開始の指示・計画の待機・停止状態 v1

| 項目 | 内容 |
| --- | --- |
| 状態 | **Server 実装済み（2026-12-24、PR #177 で main に統合 `117fb00`、Lab 検証済み、同日 17:13 JST に本番反映 `88d52c2`）。** 本番で記録開始の依頼はまだ出していない。 端末側（Android）は未実装で、端末との結合・実機・実車は未確認。§9 は所有者が決定済み |
| 目的 | 音声だけで、車を止めずに記録を始める・計測項目を変える |
| 確認した版 | Server main `7610d6e`、Android main `d4f66a7`、Windows W1（RomRaider_agent PR #121）`eeccbc3`。端末の動作はコードを読んだ結果で、動作試験はしていない |
| 関連 | [wire v1](server_agent_wire_v1.md)、[計測計画 v1](measurement_plan_v1.md)、[復旧 v1](measurement_plan_recovery_v1.md)、[表示の配送 v1](display_delivery_v1.md)、[配送の運用](../ops/plan_delivery.md) |

記録の開始は、端末が ECU の**読み取り**と保存を始めることだけを指す。ECU への書込みはない。停車の確認や、指示ごとの承認も条件にしない。

## 1. 要点

1. **記録開始**：計測計画の命令とは別の API と表にする。形は表示の配送と同じ「期限内なら何度取得してもよい指示」。期限は既定2分。
2. **計画の待機**：端末は計画を受け取って抱えず、**Server が配送待ちのまま預かる**。待つ期限を最長24時間に延ばし、次の記録で **ECU の値が届き始めてから**配送する。
3. **停止状態**：状態報告に任意の `logger_state_reason` を足し、「本人が停止」と「ECU待ち」を分ける。
4. **表示**：本人が記録を止めている間も、表示の変更は適用する（§5）。

2 と 3 は DB の変更なしで実装できる。1 は表の追加（migration 1本）が要る。

## 2. 記録開始の指示

### 2.1 計測の命令（`commands/claim`）に載せない理由

- 計測の経路は、結果が出ていない命令が1件でもあると次を配送しない。取得の応答を失うと `unknown` になり、手動の終結が要る。記録開始が計画を止め、計画が記録開始を止めることになる。
- 命令には計画・承認範囲が必須で、`action` は DB の制約で固定されている。載せる場合も migration は要る。
- 既存の端末は新しい API を呼ばないので、知らない指示を受け取らない。

### 2.2 取得 `POST /api/agent/v1/recording/claim`

要求：`protocol_version`(=1)、`device_id`、`vehicle_id`。認証・共通エラーは wire v1 と同じ。

応答（200）は `{"status":"none","recording":null}` か、次の1件。

```json
{"status": "offered", "recording": {
  "recording_request_id": "0f5c3a52-6b0e-4a52-9a53-6a1f7f0f0001",
  "device_id": "278065da-9a67-4cd4-9e4a-b01597da56b7",
  "vehicle_id": "6f58c2f3-b65d-40a1-8e54-f5eff9b02c23",
  "action": "start",
  "issued_at": "2026-12-23T09:00:00Z",
  "expires_at": "2026-12-23T09:02:00Z",
  "age_seconds": 8.4,
  "valid_for_seconds": 111.6
}}
```

- 取得は貸出ではない。有効な間は同じ指示を返す。応答を失っても取り直せばよく、`unknown` にはならない。
- `age_seconds`（発行からの経過）と `valid_for_seconds`（残り）は、応答を作った時点の Server の時計で計算する。**端末は時計の時刻を比べず、要求を送った時点からの単調時計で数える。** 端末の時計がずれていても、応答が遅れて届いても、期限後に始まらない。
- `action` は v1 では `start` だけ。知らない値は `rejected`（`unsupported_action`）にする。遠隔の停止は、今回の範囲に含めない。
- 未完了の `suspend_ai_changes` があれば `none` を返す（表示の取得と同じ）。端末がまだ停止の指示を受け取っていなくても、AI からの記録開始は渡らない。
- 404 は未対応の Server。記録開始の取得だけを止め、ほかの通信は続ける。

### 2.3 報告 `POST /api/agent/v1/recording/{recording_request_id}/reports`

| キー | 必須 | 内容 |
| --- | --- | --- |
| `protocol_version`, `device_id`, `vehicle_id`, `recording_request_id` | ○ | パスの ID と一致させる |
| `report_id` | ○ | UUID。再送では同じ ID・同じ内容 |
| `state` | ○ | `waiting_ecu` / `started` / `rejected` / `failed` / `expired` |
| `result_reason` | `started` と `waiting_ecu` 以外は○ | `[a-z0-9_.:-]{1,128}`（§2.6） |
| `run_id` | `started` は○ | 始まった（または既に記録中の）run。`waiting_ecu` でも run があれば送る |
| `reported_at` | ○ | 端末時刻（タイムゾーン付き） |

- `started` は「記録中で、いま ECU を読めていて、その run に ECU の値を1件以上保存した」こと。開始を試みただけ、GNSS/IMU だけの記録では送らない。
- `waiting_ecu` は途中経過。ECU がまだ応答しないが、期限まで試していることを示す。
- 確定は `started`・`rejected`・`failed`・`expired`。先に届いた確定結果は、別の結果で上書きしない。
- Server が期限切れにした後で、行き違いの `started` が届いたら、その報告を採用する。

| 応答 | 端末の動作 |
| --- | --- |
| 200 `recorded` / `already_recorded` | 送信待ちから外す |
| 409 `RECORDING_NOT_OPEN` | `waiting_ecu` を送ったが、もう有効でない。**開始の試みをやめる** |
| 409 `RECORDING_STATE_CONFLICT` / `REPORT_ID_CONFLICT`、404、422 | 再送しない |
| 401・403・429・5xx・通信断 | 残して再送する |

報告は、配送スイッチや端末許可が OFF になった後も受け付ける。

### 2.4 端末の手順

1. 遠隔変更の許可が ON のときだけ取得する。宛先を確かめ、確定済みの ID なら同じ報告を再送して終わる。
2. すでに記録中で ECU を読めているなら、何も変えず `started`（`already_recording`）を報告する。記録中でも ECU の値がまだない（GNSS/IMU だけを記録している）なら、その記録を続けたまま `waiting_ecu` を報告して待つ。
3. `suspend_ai_changes` を受けている、または遠隔変更を止めているなら `rejected`。
4. 本人が止めた時刻と、指示の発行時刻を比べる（§2.5）。
5. 開始の直前に残り時間を確かめ、記録を始める。ECU が応答しなければ `waiting_ecu` を報告し、期限まで試す。
6. 期限までに ECU の値を保存できなければ `expired`（`ecu_not_ready`）。
   - **この指示で始めた記録だけを止め**、指示を受ける前の状態に戻す。それまでの GNSS/IMU の記録は残す。
   - 指示の前から続いていた記録は止めない。エンジン再始動での自動開始も従来どおり効く。
   - 待っている間に本人が止めたら、すぐやめて `rejected`（`stopped_by_user_after_request`）。
7. アプリや端末が再起動したら、手元の未完了の指示では始めない。取得し直して、まだ有効なら続ける。

記録が始まった後は、期限は関係しない。

### 2.5 本人が止めた後

**止めた後に出された指示なら始める。止める前に出された指示では始めない。**（所有者の決定、2026-12-23）

- 端末は「要求を送った時点 − `age_seconds`」を発行時刻とみなす。本人の停止がそれより後なら `rejected`（`stopped_by_user_after_request`）。前後が分からないとき（再起動をまたいだ場合など）も始めない。
- `started` になった時点で「本人が停止」を解除する。ECU を待っている間と、期限切れでは解除しない。
- AI は、利用者が頼んだときだけ呼ぶ（ツールの説明に書く）。自分の判断や、過去の会話を根拠に始めない。Server は発話を確認できないので、これは技術的な保証ではない。

これは、wire v1 §6 と基本設計の優先順（安全機構 ＞ ユーザーのローカル介入 ＞ AI操作要求）に対する、「本人の停止より後に、本人が頼んだ記録開始」という例外で、両方の文書に書いた。安全停止には例外を設けない。

### 2.6 `result_reason`

| state | reason |
| --- | --- |
| `started` | （省略）、`already_recording` |
| `rejected` | `stopped_by_user_after_request`、`remote_changes_not_permitted`、`ai_changes_suspended`、`wrong_target`、`unsupported_action` |
| `failed` | `start_refused:<端末の理由>`、`storage_error`、`background_start_refused` |
| `expired` | `ecu_not_ready`、`expired_before_start` |

表にない理由も、形式を守れば送ってよい。

### 2.7 要求（MCP）

| ツール | 指定 | 内容 |
| --- | --- | --- |
| `start_recording` | `vehicle_id`、任意 `device_id`、任意 `expires_in_seconds`（30〜600、既定120） | 端末1台へ記録開始を頼む |
| `get_recording_status` | `vehicle_id`、任意 `recording_request_id`（省略時は最新） | 結果と、端末が最後に報告した状態（§4） |

- 権限は計測・表示の変更と同じ（`planner` 役割、車両の付与、スコープ `plan.draft`）。Server のスイッチと端末許可も同じものを使う（§9-2）。
- 受付は `accepted: true`・`started: false`。受け付けないときの `reason` は `delivery_disabled`、`no_permitted_device`、`device_not_permitted`、`device_ambiguous`、`safety_command_pending`。
- **重複**：同じ端末に有効な指示があれば `already_requested` と同じ ID を返す。期限は延ばさない。期限後に頼めば新しい指示になる。
- 端末が記録中に見えても断らない。Server の情報は古いことがあり、端末が `already_recording` を返せば済む。
- 結果の `outcome`：`waiting_for_device`、`fetched_by_device`、`waiting_for_ecu`、`started`、`rejected`、`failed`、`expired`。`started` は端末の報告で、`data_received` はその run の ECU の値が Server に届いたかを示す。
- 一度も取得されずに期限切れなら、「端末が圏外、待機していない、または未対応の版」と伝える。Server は端末の版で受付を断らない。
- 「過給圧を計測して記録も始めて」は、`apply_measurement_plan` の後に `start_recording` を呼ぶ。計画は §3 で待ち、記録が始まると適用される。2つを結び付ける項目は要らない。

### 2.8 保存（migration `0013_recording_requests`）

`v1_recording_requests`（宛先、要求者、発行・期限、状態、`fetched_at`、`run_id`）と `v1_recording_reports`（追記のみ）。有効な指示は端末ごとに1件を一意索引で保証する。既存の表は変えない。`db_roles.py` の権限表にも追加する。

## 3. 記録していない間の計測計画

### 3.1 変更前の動作

| 場面 | Android（`d4f66a7`） | Windows W1（`eeccbc3`） |
| --- | --- | --- |
| 停止中に計画を頼む | **取りに行かない**（`claim` は記録中だけ）。`queued` のまま15分で `expired` | 取得して `rejected`（`not_logging`） |
| 記録中だが ECU を読めていない間に頼む | 取得して適用を試み、**`failed`**（`profile_switch_refused`） | 未確認 |
| 取得と停止が行き違う | `rejected`（`not_logging` など） | 同左 |

どの場合も計画は失われ、頼み直しになる。Android は ECU を待つ間も GNSS/IMU を記録し、`logger_state` は `logging` なので、「記録中」だけを配送の条件にすると2行目が起きる。

### 3.2 Server が預かる

端末が取得して抱える方式は採らない。取得後の命令はリース30秒で `unknown` になり、`received` のまま待つと、次の計画を `change_in_progress` で断り続けるため。

| 項目 | 変更前 | 変更後 |
| --- | --- | --- |
| 期限（`expires_in_seconds` 省略時） | 常に900秒 | ECU を計測中なら900秒。**それ以外は86400秒** |
| 期限の上限 | 3600秒 | 86400秒（直接の要求だけ。手動承認の発行は変えない） |
| `claim` | 端末の状態を見ない | **ECU の値が届いている記録中だけ、新しい計画を渡す**（下の条件）。それ以外は `none` で、`queued` のまま |
| `outcome` | `waiting_for_device` | ECU を計測中でなければ **`waiting_for_recording`** |
| 適用の時機 | 次の `claim` | 記録が始まり、最初の ECU の値が Server に届いた後の `claim`。**開始直後は前の項目で記録し、続けて切り替わる** |

**`claim` で渡す条件**：直前の `reconcile` の `current_run_id`（`claim` と同じ `client_state_revision` のもの）が null でなく、**その run の ECU の観測を、Server が直近30秒以内に受信している**こと。

- 状態報告は使わない。Android は記録開始の直後、状態報告より先に `claim` を送るため、古い状態で判断してしまう。`reconcile` は `claim` の前に必ず届き、run は記録ごとに新しい。Android と W1 はどちらも、いまの版で `current_run_id` を送っている。
- ECU の項目を含まない計画は、`current_run_id` があれば渡す。
- 配送済み（`leased`）の命令の再取得には、この条件を付けない。
- 送信が遅れて30秒を超えたら、次の値が届くまで待つだけで、計画は失われない。
- 残る隙間：ECU が止まった直後の30秒以内に取得すると、rc.4 では `failed` になりうる。次の版の Android は、ECU を読めているときだけ取得することで避ける。

**期限を決めるときの「ECU を計測中」**：対象の端末の ECU の観測を直近120秒以内に受信し、最後の状態報告が `stopped`・`not_started` でないこと。

変えないこと：

- 待っているのは最新の1件だけ。別の計画を頼むと前の分は `cancelled`。同じ内容なら `already_requested`。
- 取得の後（`received` → `applying` → `applied_unverified` → `verified`）、報告、`reconcile`、`unknown` の扱いと手動終結。**待機中の計画は `queued` なので、`unknown` にならず、`reconcile` を `action_required` にもしない。**
- 配送の直前に、許可・取消・最新の計画かを確かめ直すこと。端末が適用の直前に自分で検査すること。
- 前の変更が `unknown` のままなら、新しい計画を `device_state_unresolved` で断ること。記録開始の指示はこれに影響されない。

細部：

- 記録中に頼んだ計画（期限900秒）が残ったまま停止し、停止中に同じ内容を頼まれたら、`already_requested` にせず、長い期限の計画に置き換える。
- 計画に連動する表示（`after_plan_revision_id`）は、既定の期限3600秒では先に切れる。省略時は**計画の期限まで**に延ばす（上限86400秒）。
- 受付の結果に `waiting_for_recording`（次の記録を待つか）を加えた。GNSS・IMU だけの計画でも、ECU を計測中でなければ表示は `waiting_for_recording` になるが、配送は記録中なら行う。
- 24時間待っても記録が始まらなければ `expired`。次の記録で古い計画が急に効くことを防ぐ。

### 3.3 変更する箇所

`measurement/direct.py`（期限の決定、置き換え）、`commands.py` の `claim`（渡す条件）、`measurement/service.py`（`outcome`）、`display/service.py`（連動時の期限）、`product_mcp/server.py`（説明と既定値）、Web の管理 API の既定値。命令の API の形と DB は変えない。合成端末の試験は、記録中の run と ECU の観測を送る形に直した。

## 4. 停止の理由

`POST /api/agent/v1/status` に任意の `logger_state_reason`（`[a-z0-9_]{1,64}`）を足す。`logger_state` の値は増やさない。旧 Server や既存の読み手が知らない値になるのを避けるため。

| 端末の状態 | `logger_state` | `logger_state_reason` |
| --- | --- | --- |
| 本人が停止（自動では始めない） | `stopped` | `stopped_by_user` |
| ECU待ちで、記録はしていない（エンジンが動けば自動で始める。アダプター未接続を含む） | `stopped` または `not_started` | `waiting_for_ecu` |
| そのほかの停止（自動開始が OFF など） | `stopped` または `not_started` | 省略 |
| ECU待ちだが、GNSS/IMU は記録中 | `logging` | `waiting_for_ecu` |
| ECU を記録中 | `logging` | 省略 |

- **互換**：いまの Server は知らないキーを 422 で拒否し、状態報告が丸ごと残らない。端末は `recording/claim` が 404 以外を返した Server にだけこのキーを送る。422 を受けたらキーを外して送り直し、再起動まで付けない。
- 保存先は既存の JSON 列なので migration は要らない。
- AI からは `get_vehicle_status` の `device.state.logger_state_reason` と、`get_recording_status` の `recording_state`（`recording`／`stopped_by_user`／`waiting_for_ecu`／`stopped`／`error`／`unknown`）で見える。ECU待ちは、GNSS/IMU を記録中でも `waiting_for_ecu` とし、`logger_state` を添えて区別する。最後の受信から120秒を超えたら `unknown` とし、最後の報告と受信時刻を添える。
- `get_vehicle_status` は、車両で最後に報告した1台だけを返す。Windows と Android を併用する車両では、対象の端末を見る `get_recording_status` を使う。

## 5. 本人が停止している間の表示の変更

いまの Android は、本人が記録を止めている間の表示の変更を `rejected`（`local_safety_gate:logging_stopped_by_user`）にする。表示は記録と無関係なので、**停止中も適用する**。

[表示の配送 v1](display_delivery_v1.md) を **1.3** に改めた。API・JSON・DB・Server のコードは変わらず、変わるのは端末の動作だけ。

| 箇所 | 1.2 | 1.3 |
| --- | --- | --- |
| §5 手順2 | 「利用者の停止・`suspend_ai_changes`」を確認し、停止なら `rejected` | 記録の停止は理由にしない。遠隔変更の許可 OFF・一時停止と `suspend_ai_changes` では、これまでどおり `rejected` |
| §9 | 1.2 まで | 1.3 を追加。1.2 以前の端末は、停止中の変更を `rejected` にする |

計測に連動する表示（`after_plan_revision_id`）は、計画が `verified` になるまで配送されないので、停止中は待つ。計画の適用後、表示を反映する前に記録を止めると、端末で適用中の計画がなくなり、`rejected`（`linked_plan_not_applied`）になる場合がある。そのときは、連動なしで表示を頼み直す。連動しない表示には影響しない。

## 6. 端末側の対応と互換

Android 側の回答（コードの確認による。実機は未確認）を反映した分担。

| 項目 | 内容 |
| --- | --- |
| 待機中の通信 | 停止後も前面サービスを残し、記録開始と表示の取得、状態報告を10〜30秒ごとに行う。いまは停止すると、残るのは15分ごとの送信だけになる。Server から端末を起こす手段（プッシュ通知）はない |
| 計画の `claim` | 次の版（Android PR #92 に入れる予定）では、ECU を使う計測の場合、ECU を読めてから行う。待機中は行わない。`claim` 全体を止めるので、ECU の項目を含まない計画と `suspend_ai_changes` の受け取りも、ECU を読めるまで遅れる |
| 本人の停止 | 停止と、その時点を永続化する。いまの `loggingStoppedByUser` はメモリーだけ |
| `started` | ECU の値を保存してから送る |
| 制限1 | 端末の再起動後、アプリが一度も起動していなければ、取得も開始もできない。指示は `expired` になる |
| 制限2 | 背面からの開始で位置情報の種別を付けられないと、その記録は ECU と IMU だけになることがある |

| 組み合わせ | 動作 |
| --- | --- |
| rc.4 以前の Android と新しい Server | 記録開始は取得されず `expired`。計画の待機は**端末の更新なしで効く**（ECU の値が届いてから渡すため。§3.2 の隙間は残る） |
| 新しい Android と、いまの Server | `recording/claim` は 404。計画・表示・記録はこれまでどおり |
| Windows W1 と新しい Server | 記録開始は対象外（取得しない）。計画の待機は、停止中の `current_run_id` が null なので効く。W1 の変更は要らない |
| 許可された端末が2台ある車両 | `device_ambiguous`。`device_id` を指定する |

更新は Server を先にする。

## 7. 実装

1つの PR（#177）にまとめて実装した。反映は B の手順になる。

| 部分 | 内容 | DB | 反映 |
| --- | --- | --- | --- |
| A | 計画の待機（§3）、停止の理由（§4）、表示の契約 1.3（§5、文書だけ） | 変更なし | イメージの入れ替えだけ。前の版へ戻せる |
| B | 記録開始（§2）、`get_recording_status` | `0013` を追加 | Server は DB の版が完全に一致しないと起動しないので、`api-v1`・`product-mcp`・`admin-api`・`web` と DB を同じ更新窓で入れ替える。戻すには更新前のバックアップが要る |

§4 の「404 以外なら送る」は B の API を目印にするので、停止の理由が端末から届き始めるのは B の後になる。

Server 側の試験は `tests/test_product_v1_recording.py`。端末を含む主な試験（端末の実装後）：期限後・応答の遅れ・端末の時計ずれで始まらない、同じ ID で二度始まらない、停止の前後の判定、`unknown` の計画があっても記録開始が届く、停止中の計画が次の記録で適用される、GNSS/IMU だけの記録中は渡さず ECU の値が届くと渡す、期限切れで前からの記録を止めない、旧端末と新 Server・新端末と旧 Server。Android との合成結合試験も行う。実車は別に行う。

## 8. 範囲外

遠隔の停止、予約開始、プッシュ通知、Windows の記録開始、Web からの記録開始。

## 9. 所有者の決定

すべて決定済み（1 は 2026-12-23、2〜4 は 2026-12-24）。

| # | 決めること | 決定 | 理由 |
| --- | --- | --- | --- |
| 1 | 本人が止めた後に、AI からの記録開始で始めてよいか | **止めた後に出た指示なら始める** | 止めた後に音声で再開できないと、画面の操作が要る。止める前の指示では始めないので、古い指示で勝手に再開しない |
| 2 | 許可を分けるか | **いまの「遠隔変更の許可」を使う** | 設定を増やさない。ただし許可の意味は「項目の変更」から「記録の開始」まで広がり、始まると、通常は位置情報も記録される |
| 3 | 記録開始の期限 | **2分**（30秒〜10分で指定可） | 取得の間隔と ECU の接続を待てる長さで、忘れた頃に始まらない |
| 4 | 計画が待つ長さ | **24時間** | 翌日の運転にも効く。それより古い計画は頼み直す |
