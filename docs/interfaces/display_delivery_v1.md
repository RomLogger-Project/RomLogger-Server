# 表示設定の配送契約 v1（S12、#76 / #94）

| 項目 | 内容 |
| --- | --- |
| 版 | **1.3**（2026-12-24）。本人が記録を止めている間も表示を変える（端末の動作だけ）。1.2 で内蔵の表示に `monitor` を加えた。1.1 から端末は停車を待たずに反映する。API・JSON の形・DB は 1.0（2026-12-22）と同じで、1.0・1.1 の端末もそのまま使える（§9）。以後の変更は後方互換の追加だけにし、互換性を壊す場合は `/display/v2` を設ける |
| 指示書 | [S11〜S13](https://github.com/RomLogger-Project/RomLogger-Server/blob/aa0cd3ef260b7145929dd0c8150e0fd7015aed94/docs/instructions/2026-12-22_S11-S13_ai_integration.md) C 節 |
| 対象 | Server（`product_v1/display/`）と Android（`RemoteDisplayPresetReceiver`、`DisplayPresetValidator`） |
| 表示 JSON | Android の既存形式 schemaVersion 1（`DisplayPreset.kt`、Android main `8d4a494`）を**そのまま**使う |
| 合成例 | [examples/display_v1/](examples/display_v1/)（ID・値はすべて架空。Server の試験で実装と照合する） |

表示の変更は、何をどう見せるかだけを変える。取得項目・周期・run・計測 revision は変えない。ECU とは通信しない。

## 1. 計測配送との分離

表示は `commands/claim`・`commands/{id}/report`・`reconcile` を**使わない**。専用の2つの API を使い、保存先の表も別にする。

- 計測の経路では、結果の出ていない指示が1件でもあると次を配送しない。結果待ちの表示をそこに載せると、計測の変更が止まるため分けた。
- 旧端末は新しい API を呼ばないので、未知の指示を受け取らない。既存 API の形と応答は変わらない。
- 表示の指示を `last_command_id` や `local_execution_records` に載せてはならない（reconcile が整合しなくなる）。

## 2. 端末 API

認証は既存の端末トークン（`Authorization: Bearer`）。本文上限は 16 KiB。エラーは wire v1 の共通形式。

### 2.1 取得 `POST /api/agent/v1/display/claim`

要求：`protocol_version`(=1)、`device_id`、`vehicle_id`。応答（200）：

- `{"status":"none","display":null}`：いま有効な指示はない。
- `{"status":"offered","display":{…}}`：端末宛ての有効な指示1件。

| `display` のキー | 内容 |
| --- | --- |
| `display_request_id` | 指示の ID（UUID）。重複判定に使う |
| `device_id` / `vehicle_id` | 宛先。端末は自分の登録と一致することを確認する |
| `source` | `built_in`（既存プリセット）または `custom`（項目指定） |
| `after_plan_revision_id` | `null` は**表示単独**。UUID は**計測成功に連動**（§4） |
| `issued_at` / `expires_at` | 発行時刻と期限（RFC 3339） |
| `content_hash` | `preset` の Server 側ハッシュ。端末は再計算せず、同じ ID で内容が変わっていないかの比較だけに使う |
| `preset` | 表示 JSON（§3）。`DisplayPresetValidator.decode` にそのまま渡せる |

**取得は貸出ではない。** 有効な間は同じ指示を何度でも返す。応答を失っても取り直せばよく、`unknown` 状態や手動の終結は不要。新しい指示を登録すると、端末ごとに古い未完了の指示は `superseded` になり、以後は返さない。

取得間隔は計測の claim と同じ周期・同じ backoff でよい。計測の claim と順序の依存はない。404 は表示配送に未対応の Server なので、表示の取得だけを止める（計測には影響させない）。

### 2.2 報告 `POST /api/agent/v1/display/{display_request_id}/reports`

| キー | 必須 | 内容 |
| --- | --- | --- |
| `protocol_version`, `device_id`, `vehicle_id`, `display_request_id` | ○ | パスの ID と一致させる |
| `report_id` | ○ | UUID。再送では同じ ID・同じ内容を送る |
| `state` | ○ | `held` / `applied` / `rejected` / `failed` / `expired` |
| `result_reason` | `applied` 以外は○ | `[a-z0-9_.:-]{1,128}`（§6）。値・位置・ID を入れない |
| `displayed_preset_id`, `displayed_preset_version` | `applied` は○ | 報告時点で**実際に表示している**プリセット。`applied` 以外でも、従来表示の維持を示すため送ることを推奨する |
| `reported_at` | ○ | 端末時刻（タイムゾーン付き） |

| 応答 | 意味と端末の動作 |
| --- | --- |
| 200 `recorded` / `already_recorded` | 記録済み。送信待ちから外す |
| 409 `DISPLAY_NOT_OPEN` | `held` を送ったが、Server では置き換え・取消・期限切れ。**保留を破棄し、旧表示を維持する** |
| 409 `DISPLAY_STATE_CONFLICT` | 別の確定結果が記録済み。再送しない |
| 409 `REPORT_ID_CONFLICT` | 同じ `report_id` で内容が違う。再送しない |
| 404 `DISPLAY_NOT_FOUND` | この端末宛ての、配送済みの指示ではない。再送しない |
| 422 | 形式不正、または `applied` の表示 ID が指示と違う（`DISPLAYED_PRESET_MISMATCH`）。再送しない |
| 401・403・429・5xx・通信断 | 未送信として残し、既存の報告と同じ backoff で再送する |

報告は配送スイッチや端末許可が後で OFF になっても受け付ける。停止は新しい指示を止めるもので、結果を捨てるものではない。

## 3. 表示 JSON

`schemaVersion`・`presetId`・`version`・`name`・`widgets[]`（`parameterId`, `label`, `unit`, `style`, `min`, `max`, `warnLow`, `warnHigh`, `decimals`, `staleAfterMs`, `scale`）。未知のキーは送らない。`warnLow`・`warnHigh`・`scale` は不要なら省略する。

| `source` | `presetId` / `version` | 端末の扱い |
| --- | --- | --- |
| `built_in` | `standard` / `engine` / `driving` / `logger` / `monitor`（1.2 で追加）。内容は [`builtin_presets.json`](../../product_v1/display/builtin_presets.json)（Android rc.4 `54aefbf` と同一） | 同じ ID の**端末内蔵の定義**を表示してよい。その場合は版が違っても拒否せず、実際の版を報告する |
| `custom` | `presetId` は常に `custom`。`version` は車両ごとに Server が単調増加で付ける。直近と同じ内容なら同じ版を再利用する | 受信内容を検証し、適用済みの `custom` より古い版は `display_preset_version_not_newer` で拒否する。比較は同じ車両の中だけで行う |

いま表示中の内容と同じ指示は、エラーにせず `applied`（`result_reason` は `already_active`）とする。

Server は配送前に次を検査し、不合格なら登録しない。端末も `DisplayPresetValidator` で独立に検査する。

- 項目：標準語彙（ECU 12・GNSS 9・IMU 6）または表示する端末自身の最新の能力一覧（[S11](capability_snapshot_v1.md)）にあること。重複なし、1〜12 個。読み取り非対応（`unsupported`）と分かっている項目は `custom` で拒否する
- 単位：項目の単位と同じか、次の表示変換だけ。`scale` は Server が決める。`C`→`°C`、`m/s^2`→`m/s²`、`multiplier`→空文字（いずれも 1）、`m/s`→`km/h`（3.6）
- 形式：`ANALOG` / `DIGITAL` / `BAR`
- 数値：有限で絶対値 1,000,000 以下、`min < max`、`warnLow < warnHigh`、`decimals` 0〜4、`staleAfterMs` 500〜600000
- 文字：`name` 40 文字、`label` 24 文字まで。制御文字、`<` `>`、URL を拒否する
- IMU の `label` に「横G」「前後」など車両基準の向きを付けない（端末の取り付け向きが未確定のため）
- 任意コード、画像、外部 URL、自由配置は形式に存在せず、未知のキーとして拒否する

計測していない項目を表示に含めてもよい。端末は 0 ではなく「未取得」と表示する。

## 4. 表示単独と計測連動

| 種類 | `after_plan_revision_id` | 配送の条件 |
| --- | --- | --- |
| 表示単独 | `null` | すぐに配送できる |
| 計測連動 | 計測計画の ID | 同じ端末がその計画を `verified` と報告し、かつその計画が車両の現在の計画である間だけ配送する |

- 計測が `failed`・`rejected`・`expired`・`cancelled` なら、Server は表示の指示を `cancelled`（`measurement_not_applied`）で閉じ、**配送しない**。計測計画が別の計画に置き換わった場合は `measurement_replaced`。どちらも旧表示のまま。
- 計測が進行中または `unknown` の間は待つ。待っている間も表示の期限は延びない。
- 端末も反映の直前に、適用済み計画が `after_plan_revision_id` と一致することを確認する。一致しなければ `rejected`（`linked_plan_not_applied`）。計画の適用後、表示の反映前に記録を止めた場合も同じ結果になりうる。そのときは連動なしで頼み直す。
- 表示の失敗・拒否・保留は、計測の結果を変えない。

## 5. 状態と端末の手順

| Server の状態 | 意味 | 確定 |
| --- | --- | --- |
| `queued` | 端末の取得待ち。取得済みなら `fetched_at` あり。計測待ちは結果照会で `waiting_for_measurement` と示す | — |
| `held` | 1.0 の端末だけが報告する。端末が受け取り、停車待ちで保留中 | — |
| `applied` / `rejected` / `failed` | 端末の報告による結果 | ○ |
| `expired` / `superseded` / `cancelled` | Server が期限・置き換え・取消で閉じた。または端末が `expired` と報告した | △ |

△：Server が閉じた後に、行き違いで適用済みだった端末の結果（`applied`・`rejected`・`failed`・`expired`）が届いたら、その報告を優先して記録する。端末が報告した確定結果は、別の結果で上書きしない。

端末の手順：

1. **受信**：宛先、期限、`display_request_id` の重複を確認する。確定済みの ID は再適用せず、同じ報告を再送する。
2. **許可と停止**：端末の遠隔変更の許可（既定 OFF、ON は永続）と、遠隔変更の一時停止・`suspend_ai_changes` を確認する。許可が OFF なら取得自体を行わない。受信後に OFF や停止になったら `rejected`。**本人が記録を止めていることは、断る理由にしない**（1.3）。
3. **検証**：表示 JSON を検証する。不正なら `rejected`、旧表示を維持する。
4. **反映の直前**：期限・許可・停止・連動計画を再確認する。期限切れは `expired`。受信後すぐに反映できなかった場合（再起動など）は、可能なら再度 claim し、`none` または別の ID が返ったら破棄する。圏外なら、手元の期限内に限り反映してよい。
5. **反映**：保存して表示を切り替え、`applied` を報告する。失敗したら旧表示に戻し `failed`。適用済みの表示は再起動後も維持する。

**走行中・停車中・停車不明のどれでも反映する。** 車速は条件にせず、反映を遅らせない。音声の指示で、車を止めずに表示を変えるためのものだからである。その代わり、走行中に操作や確認を求めない。確認ダイアログや、触らないと消えない通知を出さず、1回で切り替える。

期限は 60〜86400 秒、既定 3600 秒。計画に連動し、期限を省略したときは、計画の期限が長ければそこまで延ばす（2026-12-24）。登録後は延長しない。

## 6. `result_reason`

端末は次を使う。表にない理由を送ってもよいが、形式は守る。

| state | reason |
| --- | --- |
| `held` | 1.0 の端末のみ：`vehicle_moving`、`stop_state_unknown` |
| `applied` | （省略）、`already_active` |
| `rejected` | `display_preset_invalid`、`display_preset_version_not_newer`、`unsupported_schema_version`、`wrong_target`、`linked_plan_not_applied`、`remote_changes_not_permitted`、`local_safety_gate:remote_changes_paused_by_user`、`local_safety_gate:ai_changes_suspended`、`rejected_by_user` |
| `failed` | `display_apply_refused`、`display_save_failed` |
| `expired` | `expired`、`expired_while_held`（1.0 の端末のみ） |

Server が閉じた理由：`expired`、`replaced_by_newer_request`、`cancelled_by_requester`、`measurement_not_applied`、`measurement_replaced`。

## 7. 許可

**新しい許可や環境変数は設けず、既存の「遠隔変更の許可」を表示にも適用する。** 表示は計測より影響が小さく、許可を分けると利用者の操作が増えるだけになるため。

| 層 | 条件 |
| --- | --- |
| 要求者 | `planner` 役割と車両の権限（MCP はスコープ `plan.draft` も）。Web は owner |
| Server のスイッチ | `ROMLOGGER_ENABLE_COMMAND_CLAIM` と `ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY`（本番は `ROMLOGGER_PLAN_DELIVERY`、既定 OFF） |
| 端末ごとの許可 | `plan_delivery_mode='simulated'`（歴史的な名前。所有者が一度だけ設定） |
| 停止 | 未完了の `suspend_ai_changes` があれば、登録も配送もしない |
| 端末 | 端末側の許可・停止が最後に決める |

指示ごとの承認や時間制限の許可は設けない。失効した端末は認証で拒否される。

## 8. 要求と結果照会（MCP・管理 API）

内部関数 `product_v1.display`：`request_display_change`、`get_display_status`、`list_display_options`、`cancel_display_request`。

| 入口 | 指定 | 結果 |
| --- | --- | --- |
| MCP | `apply_display_preset` | `get_display_status` |
| 管理 API | `POST /admin/v1/display/requests`、`POST /admin/v1/display/requests/{id}/cancel` | `GET /admin/v1/display/requests?vehicle_id=`、`GET /admin/v1/display/requests/{id}` |

指定は `preset_id`（内蔵5種）か `widgets`（項目指定、`name` 任意）の**どちらか一方**。`widgets` は `parameterId` だけでもよく、省略値は内蔵プリセットの定義から補う。補えない項目は `min` と `max` が要る。

受付は `accepted: true`・`applied: false`。同じ端末・内容・連動計画の未完了の指示があれば `already_requested` を返し、二重登録も期限延長もしない。受け付けられないときは `accepted: false` と `reason` を返し、**何も変更しない**。

| `reason` | 意味 |
| --- | --- |
| `validation_failed` | §3 の検査に不合格（`problems` に項目と理由） |
| `delivery_disabled` / `no_permitted_device` / `device_not_permitted` / `device_ambiguous` / `safety_command_pending` | 計測の直接変更と同じ |
| `linked_plan_not_available` | 連動先の計画がこの端末に発行されていない、失敗済み、または現在の計画ではない |

結果照会の `outcome`：`waiting_for_measurement`、`waiting_for_device`、`fetched_by_device`、`held`、`applied`、`rejected`、`failed`、`expired`、`superseded`、`cancelled`。`applied` は端末がそう報告したことを示し、受付や取得とは区別する。

## 9. 版と互換

| 版 | 端末の動作 |
| --- | --- |
| 1.0（2026-12-22） | 停車を確認できたときだけ反映し、走行中・停車不明は `held` |
| 1.1（2026-12-23） | 停車を待たずに反映する。`held` を送らない |
| 1.2（2026-12-23） | 1.1 と同じ。内蔵の表示に `monitor` がある（Android rc.4 以降） |
| 1.3（2026-12-24） | 本人が記録を止めている間も反映する。1.2 以前の端末は `rejected`（`local_safety_gate:logging_stopped_by_user`）にする |

変わるのは端末が反映する時機と内蔵の表示の種類だけで、要求・応答・報告の形と保存先は同じ。そのため `/display/v2` は設けない。Server は端末の版を区別せず、更新の順序も問わない。

- **1.0 の端末と新しい Server**：これまでどおり `held` を受け付け、停車後の `applied` を記録する。409 `DISPLAY_NOT_OPEN` も残す。
- **1.1 の端末と古い Server**：`held` を経ない `applied` は 1.0 でも正しい報告なので、そのまま動く。
- **`monitor` を持たない端末（rc.3 以前）に `monitor` を送った場合**：端末は `rejected`・`display_preset_invalid` を報告し、元の表示を続ける。Server は端末の版を知らないので、受付では止めない。
- 端末を 1.0 から 1.1 以後に更新したとき、保留中の指示が残っていれば、手順 4 の再確認をしてから反映する。

1.0 の停車条件は、#76（2026-12-19）の受入条件案と #94、S12 の指示書（「停車不明時は自動反映しない」）から入った。製品の要件定義は、停止時限定を最終仕様にしないとしている（[FR-SAFE-002](../system_requirements.md)、計測変更についての要件）。判断の記録は [ADR-035](../design_decisions.md)。
