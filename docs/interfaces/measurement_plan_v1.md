# 計測計画 v1（#71 / S3-C）— 作成・明示承認・模擬配送

| 項目 | 内容 |
| --- | --- |
| 状態 | 2026-12-20 S3-C 実装（Draft PR、base=`sprint/server-s2-s4`、未マージ）。→ 2026-12-20 PR #88 で main に統合（`40058fd`） |
| 指示書 | [S3-C](../instructions/2026-12-20_S3C_measurement_delivery.md) / [統括](../instructions/2026-12-20_S2-S4_parallel.md) |
| 上位 | [共有契約 §4](server_s2_s4_shared_contracts.md) / [wire v1 IF-005/006](server_agent_wire_v1.md) / [OpenAPI 1.2.0-draft](agent_api_v1.openapi.json) |
| 実装 | `product_v1/measurement/`、migration `0006_measurement_plans` |
| 解禁状態 | 既定は無効。2026-12-22 #151 から、所有者が有効にした環境では、許可した端末（`plan_delivery_mode='simulated'`、歴史的な名前）へ承認・発行済みの計画を常設で配送できる（[運用手順](../ops/plan_delivery.md)）。以下の「模擬端末」は「配送を許可した端末」と読み替える。実車での動作は未確認 |

## 0. 直接の計測変更（2026-12-22 #154、通常の経路）

`request_measurement_change(principal, vehicle_id, purpose, parameters, device_id=None, expires_in_seconds=None)`。MCP `apply_measurement_plan` と管理 API `POST /admin/v1/plans/apply` が使う。**1回の要求で検証・記録・配送登録まで行い、人の承認・ハッシュ入力・発行操作は要らない。** §3 の手動承認は互換のため残す。

**受け付ける条件（すべて）**：`planner` 役割と車両の権限（MCP ではスコープ `plan.draft` も）、配送スイッチ（2フラグ）、未失効で配送を許可した端末、下の技術検証。端末が複数なら `device_id` を求め、推測しない。要求の期限は60〜86400秒で、延長しない。省略すると、ECU を計測中なら900秒、それ以外は86400秒。

**記録していないとき（2026-12-24）**：計画は配送待ちのまま Server が預かり、端末の現在の run で ECU の値を直近30秒以内に受信してから渡す。古い計画の待ち方・置き換えは[記録開始 v1](recording_start_v1.md) §3。

**技術検証**（§2 の検証に追加）：

| コード | 内容 |
| --- | --- |
| `KLINE_CAPACITY` | ECU 項目数と周期が K-Line の見込み容量を超える。Android の `KLineCapacity` と同じ式（4800 bps、要求ごとの待ち 8 ms、余裕 90%。8 ms は所有者の車での実測（10番地まで）で、それより長い要求は**外挿**）。Server は項目ごとの応答バイト数を知らないため、最も軽い1バイトとして数える。合格しても端末で容量超過になることがある。逆に、端末は実際に読める項目だけを数えるため、未検証の項目が多いと Server の方が厳しくなる |
| `RATE_TOO_LOW` | 端末アプリの下限（ECU 0.1、GNSS 0.2、IMU 1.0 Hz）より低い |
| `MIXED_RATES` | 同じ種別（ECU／GNSS／IMU）の中で周期が異なる。1周期で読むため、端末も拒否する |

**ECU の周期の省略（2026-12-23 改訂）**：`rate_hz` の省略と `null` は同じ意味。0 は不正な値。

| 要求 | 端末へ送る値 | `KLINE_CAPACITY` の検査 |
| --- | --- | --- |
| ECU の全項目で省略 | `null` のまま。端末が読める最大の速さで読む | しない（守るべき周期がない）。項目数の上限20は適用する |
| 一部だけ指定（指定は1種類） | 省略した ECU 項目にも、指定した周期を入れる（1周期で読むため） | する |
| 全項目で指定 | 指定どおり | する |

GNSS・IMU の省略は従来どおり `null` のまま送り、端末の既定値になる。結果の `parameters[].rate_hz` が `null` なら、Server は周期を決めていない。実際の速さは届いた記録で見る。

`null` を最大の速さと読むのは Android rc.4 以後（Android PR #89）。それより古い版は 5 Hz と読み、自分の容量計算で 5 Hz に収まらない計画（1バイトの項目だけでも13項目以上）を失敗として報告し、いまの計測を続ける。改訂前は Server が収まる周期に下げて送っていたため、この場合だけ古い版で動作が変わる。JSON の形、`schema`（`romlogger.measurement_plan.v1`）、DB は変えていない。

検証には、適用する端末自身の[能力情報](capability_snapshot_v1.md)を使う（指定した端末が対象外、または許可端末が複数で決められないときは、項目の検証より先に断る）。未検証（`UNVERIFIED_CAPABILITY`）は警告だけで受け付け、読めるかは端末が確かめる。

**結果**：

- 受付：`accepted: true`、`state` は `queued` か `already_requested`（同じ端末・項目・周期の要求がまだ完了していない。二重登録も期限延長もしない）、`applied: false`、`plan_revision_id`、`command_id`、`device_id`、`expires_at`、`parameters`、`warnings`、`waiting_for_recording`（次の記録を待つか）。
- 拒否：`accepted: false`、`reason`、`message`。**何も変更しない**（いまの計画・タスク・配送待ちはそのまま）。

| `reason` | 意味 |
| --- | --- |
| `validation_failed` | 技術検証に不合格。`problems` と `suggestions`（下げるべき周期など）を返す |
| `delivery_disabled` | Server の配送スイッチが無効 |
| `no_permitted_device` / `device_not_permitted` / `device_ambiguous` | 許可端末なし／指定端末が対象外／複数あり（`device_ids` を返す） |
| `change_in_progress` | 端末が前の変更を取得・適用中。途中で置き換えると結果が不明になるため待つ |
| `device_state_unresolved` | 前の変更の結果が不明。端末の報告か `resolve-unknown`（§3）が必要。登録しても配送されないため受け付けない |
| `safety_command_pending` | 未完了の停止指示がある |

本人・権限・入力形式の問題は従来どおり `PlanError`。配送待ちのまま新しい要求が来たら、古い方を `cancelled` にして置き換える。

**記録**：`v1_approval_scopes`／`v1_plan_decisions` は配送契約に必要なので作るが、`approved_by`／`decided_by` は `direct:<要求者>`、`reason` は「技術検証に合格、人の承認なし」の固定文。範囲はその要求だけで、期限も要求と同じ。取消は手動承認と同じ `revoke`。

**`get_plan_status` の追加キー**：`approval.basis`（`direct_request`／`manual`）、`commands[].result_reason`（端末が報告した失敗・拒否の理由）、`outcome`（最新の配送の要約：`waiting_for_device`／`waiting_for_recording`／`fetched_by_device`／`applying`／`applied_not_observed`／`observed`／`observed_synthetic`／`failed`／`rejected`／`expired`／`cancelled`／`unknown`、配送なしは null）。`state` は「まだ配送できるか」だけを示し、適用後でも期限が来れば `expired` になる。結果は `outcome` で見る。

端末との通信（claim／report／reconcile）と DB の構成は変えていない。

## 1. 流れと状態（手動承認の経路）

```
能力snapshot ─▶ create_plan_draft (planner/MCP可) ─▶ [draft]
                                   │ CLI approve（内容ハッシュ先頭12桁の復唱）
                                   ▼
                              [approved] ─ CLI issue ─▶ command queued
                                   │                       │ claim（模擬端末のみ）
                                   │                       ▼
                                   │                 leased ─▶ received ─▶ applying ─▶ applied_unverified ─▶ verified
                                   │                       （report。lease切れ/失効/上書きは unknown、自動再送なし）
                                   └ revoke / 期限 / 新計画承認で superseded
```

計画 `state`: `draft` / `approved` / `rejected` / `expired`（draft期限または承認期限切れ）/ `revoked` / `superseded`（同taskの新revision、または同車両の別計画が承認された）。

`get_plan_status.commands[].stages` は**別々の状態**として返す:

| stage | 値 | 根拠 |
| --- | --- | --- |
| `accepted` | `pending` / `approved` | 人の明示承認（`v1_plan_decisions`） |
| `delivery` | `pending`（queued）/ `leased` / `delivered` | Server の配送リース |
| `application` | `not_started` / `received` / `applying` / `applied_unverified` / `verified` / `failed` / `rejected` / `expired` / `cancelled` / `unknown` | 端末 report（端末の主張） |
| `quality` | `not_applicable` / `unverifiable` / `awaiting_observations` / `observed` | **Server が受信した観測**から独立に判定。**最初の**適用報告の profile 集合（単数 `observed_profile_revision_id` と M3 #145 の任意 `observed_profile_revision_ids` の和集合、同端末・同車両に登録済み、sensor_kind ごとに1件）と時刻を基準に、(1) 命令と同じ車両・端末、(2) 計画の各項目が集合内のちょうど1つの profile に同じ sensor_kind・unit で含まれ、その profile の観測、(3) 命令の発行以降に Server が受信（S13-F。以前は「適用報告の受信以降」で、圏外復旧で記録が先に届くと数えられなかった）、(4) 端末時計で適用報告の `reported_at` 以降に取得、をすべて満たす観測だけを数え、**同一 run 内で計画の全項目がそろったとき**だけ `observed`（別 run の組合せは不可）。旧profileや適用前取得の後着再送は数えない。項目を含まない profile（単一 revision の旧クライアントで GNSS/IMU を含む計画等）・profile不明は `unverifiable`、kind/単位不一致は `unverifiable`（`observed_profile_parameter_mismatch`）。結果に `observed_profile_revision_ids`・`run_id`・`per_sensor[]`・`source_kinds`／`synthetic` を付け、合成を実測扱いしない。値そのものは返さない |

## 2. 公開関数（MCP 境界、共有契約 §4）

`from product_v1.measurement import list_plannable_parameters, create_plan_draft, get_plan_status, PlanError, LIMITS`。
直接の計測変更は `request_measurement_change`（§0）。手動の承認・却下・失効・配送発行は `product_v1.measurement.approval`（`__init__` から再公開しない）で、管理CLIと管理API（[admin_api_v1_plans.md](admin_api_v1_plans.md)、Access JWT＋オーナー許可リストで認証。2026-12-21 W4-A 追記）からのみ使う。MCP からは使わない。

- 全関数の先頭で `Principal.may_access(vehicle_id)` と役割を検証。他車両・不存在は同じ `not_found`。
- `list_plannable_parameters`（reader / planner / approver）: 最新 capability snapshot（端末ごと。選び方は[能力情報 v1 §3](capability_snapshot_v1.md)）の ECU 項目（`verified = availability=='verified_readable'`、`unsupported` も表示）＋ #68 固定表の GNSS/IMU（Server に証跡がないため常に `verified=false`, `availability="defined"`）。
- `create_plan_draft`（planner）: 引数は契約どおり。`expires_in_seconds` は 60〜604800 の整数（必須）。結果に `content_hash` を**追加**（契約キーはすべて維持）。
  - 構造エラー（空、201件以上、重複ID、未知キー、rate≤0、目的0/501文字超、期限範囲外）は保存せず `invalid_argument`／`limit_exceeded`。
  - 意味エラーは保存して `validation.ok=false`: `UNKNOWN_PARAMETER`、`UNSUPPORTED_PARAMETER`、`RATE_TOO_HIGH`、`TOO_MANY_PARAMETERS`。警告: `UNVERIFIED_CAPABILITY`。
  - `base_plan_revision_id` が**未承認draft**のtaskなら同task内に revision+1（旧revisionは superseded）。承認済み/稼働中のbaseなら**別task**の新draftとし、稼働中計画には触れない（未承認draftが現行計画を上書きしない＝旧設定維持）。
- `get_plan_status`（reader / planner / approver）: 契約キー＋追加キー `revision_number`、`content_hash`、`validation`、`draft_expires_at`、`parameters`、`commands[].{device_id,expires_at,stages}`。
- エラーは `PlanError(code, message, details)`。コードは §3 と同じ体系。CLI専用関数のみ `conflict`（状態競合）を追加で使う。

上限（`LIMITS`、2026-12-23 改訂）: ECU 64項目・20 Hz（以前は20項目・10 Hz）、GNSS 9項目・10 Hz、IMU 6項目・50 Hz、合計79項目。`rate_hz=null` は §0 のとおり。

### 2.1 ECU の上限の根拠と守り方（2026-12-23）

- **20項目の由来**：Windows 版の `profile.maxParams`。2026-09-21 に、応答の「残り51バイト」待ちの時間切れと再接続が続き、データが取れない時間があった。項目が多すぎたと推測して設けた値で、原因は確定していない。
- **64項目・20 Hz**：Android rc.4 が受け付ける値に合わせた。周期の指定は、実際には `KLINE_CAPACITY` の式が先に効く（1項目で20 Hz、10項目で7.6 Hz、20項目で4.4 Hz、40項目で2.4 Hz、64項目で1.4 Hz まで。1バイトの項目だけの場合）。20 Hz を超える固定周期は端末が受け付けない。
- **確認した範囲**：この車の ECU が1回の要求で読めたのは43番地まで。44番地は3回とも、84番地も応答がなかった（2026-12-23、X270）。40番地の連続応答は毎秒10.2回で失敗なし。1つの要求に入る項目は、ECU が応答しなければその回はすべて欠ける。
- **未確認の範囲**：要求を分けて読むときの実際の速さと、64項目の計測。
- **40番地ごとの分割**：端末は1つの要求を40番地までに抑え、超える分を分けて読む（Android rc.4）。1要求ごとに35.1 ms が加わる。Server は1項目を1番地と数え、41項目以上で2要求分として計算する。複数バイトの項目や変速機の項目（別の要求になる）を含む計画は、端末が正しい番地数と要求数で判定し、無理な固定周期を断る。

| 起こりうること | 守り方 |
| --- | --- |
| 旧版の端末に20項目を超える計画が届く | Android rc.3 以前は、切り替える前に項目数の検査で断り（`rejected`）、いまの計測を続ける |
| 切り替えた後、8秒以内に ECU の値を1件も記録できない | 端末が失敗を報告し、条件が合えば元の計測へ1回だけ戻す。戻せなければ ECU の読取は止まる |
| 値は出るが、半分以上の読み取りに失敗する、または見込みの半分の速さも出ない | 端末が切り替え後の数秒を見て、元の計測へ戻す。周期を省略した計画は、項目数から計算した見込みの速さと比べる。見込みが0.5 Hz 未満の計画と、切り替え前の読み取りが正常でなかった場合は判定しない |
| 途中で連続応答が3回失敗する | 端末が、1回ずつの要求に落とす |
| 読めるが遅い | 自動では戻らない。項目を減らして要求し直す（MCP の説明で、必要な項目だけを選ぶよう促す） |

Server は端末の上限や読み方（連続応答か1回ずつか）を知らない。能力情報にその欄はなく、版の文字列からの推測もしない。最後の判断は端末が行う。

## 3. 明示承認（管理CLI）

```
python -m product_v1.measurement.cli --operator NAME show    --plan-revision-id P   # confirm_hash を表示
python -m product_v1.measurement.cli --operator NAME approve --plan-revision-id P --confirm-hash XXXXXXXXXXXX [--accept-unverified] [--approval-seconds 3600]
python -m product_v1.measurement.cli --operator NAME issue   --plan-revision-id P --device-id D [--expires-in 900] [--expected-profile-revision-id R]
python -m product_v1.measurement.cli --operator NAME reject|revoke --plan-revision-id P [--reason ...]
python -m product_v1.measurement.cli --operator NAME simulated-device --device-id D --on|--off
python -m product_v1.measurement.cli --operator NAME resolve-unknown --command-id C --as failed|cancelled --reason TEXT --device-state-checked   # M3 #144
```

- 承認は内容ハッシュ先頭12桁以上の復唱が必須。自然言語・AI提案のみでは承認されない。承認時に**最新能力で再検証**し、未検証項目は `--accept-unverified` を明示しない限り拒否。
- 承認は1 revision に1回（DB 部分一意索引）。`v1_approval_scopes`（`allowed_actions={apply_measurement_plan,suspend_ai_changes,restore_basic_logging}`＝非作動の安全制御を計画承認で失わない。実際の配送可否は従来どおり `DELIVERABLE_ACTIONS`／模擬端末ゲート。既定1時間・最大24時間）と `v1_plan_decisions`（追記専用）を同一トランザクションで作成し、task を `active`、同車両の旧 active task を `completed` にする（旧 lease は次の claim で `unknown`）。旧 active task に未終結（queued/leased/received/applying/applied_unverified/unknown）の apply 以外のコマンドがあれば承認を `conflict` で拒否し、何も変更しない（安全コマンドを黙って配送不能にしない。統括レビューP1）。
- `issue` は承認中の計画・同車両の失効していない**模擬端末（`plan_delivery_mode='simulated'`）**にのみ、1端末1計画あたり未終結1件まで。`expires_at` は承認期限を超えない。一度も lease されずに期限切れになった `queued` は、状態表示では `expired`（`not_delivered`）とし、同じ計画・端末への次の `issue` のときに DB でも `expired` に閉じて再発行できる（#151）。lease 済みのものは期限切れでも再発行できない。
- `revoke` は scope を失効し、queued は `cancelled`、leased は次の claim で `unknown`（実行有無を断定しない）。
- CLI関数は役割を先に検証する（approver 以外には計画の存否を区別させない）。
- 操作者名は `cli:<operator>` として `approved_by`/`decided_by` に記録。
- **unknown の終結（M3 #144）**: `resolve-unknown` は `status='unknown'` のコマンドと、**期限（`expires_at`）を過ぎても `received`／`applying`／`applied_unverified` のまま端末が沈黙したコマンド**（#147 レビュー P1）だけを、操作者が端末の実状態を確認したうえで（`--device-state-checked` 必須）理由（1〜500文字。秘密・トークン・位置を書かない）付きで `failed` か `cancelled` にする。成功系（`verified` 等）にはできず、再配送・自動再実行もしない。追記専用の `v1_command_resolutions`（migration `0010`、1コマンド1件、更新・削除禁止）に記録し、状態更新と同一トランザクション。車両行ロックで端末 report と直列化し、先に遅延 report が届いて対象状態でなくなっていれば `conflict`。期限内の進行中コマンドは終結できず、自動で状態を変えることも再配送することもない、終結後に届いた遅延 report は、異なる状態なら終端状態からの遷移として 409 `COMMAND_STATE_CONFLICT`、終結と同じ状態（例：failed）なら状態を変えずに監査用 report として記録（200）。終結で同端末の claim 停止が解け、以後は**新たに明示発行された**コマンドだけが配送される。`get_plan_status.commands[]` に任意 `resolution{by:"operator",previous_status,resolved_status,resolved_at}`（`previous_status` は unknown／received／applying／applied_unverified）（理由本文は返さない）。Web UI・管理 API への接続は後続。

## 4. 配送の最小拡張（wire v1 後方互換）

- **claim**: `apply_measurement_plan` は次をすべて満たすときだけ候補になる — 既存 `ROMLOGGER_ENABLE_COMMAND_CLAIM=true`、`ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY=true`、端末 `plan_delivery_mode='simulated'`、計画に同一 approval scope・同一 content hash の承認があり revoke されていない、既存の task/scope/期限/最新revision/端末失効条件。適用対象は**新しい**計画なので、他 action と違い `current_plan_revision_id` との一致を求めない（一致していれば適用済みとして配送しない）。
- lease 応答に任意 `measurement_plan`（`schema`, `plan_revision_id`, `content_hash`, `purpose`, `capability_snapshot_id`, `parameters[{parameter_id,name,unit,sensor_kind,rate_hz}]`）を追加。他 action の応答は不変。
- **report**: `apply_measurement_plan` の `applied_unverified`/`verified` は `observed_profile_revision_id`（同端末に登録済み）が必須。無ければ 422 `OBSERVED_PROFILE_REQUIRED` / `UNKNOWN_PROFILE_REVISION`。他 action の report は不変。
- **report の受領再確認（#150 / #151）**: `apply_measurement_plan` の `received` は、現在の状態が `leased`／`unknown` のとき claim と同じ条件（承認・scope・最新改訂・端末許可・配送フラグ）を再確認し、満たさなければ 409 `COMMAND_STATE_CONFLICT` を返す。報告は保存せず、`leased` は `unknown` にする（実行していないとは断定しない）。コマンド自身の期限切れだけでは断らない（端末が `expires_at` を判定して `expired` を報告する。`unknown` からの `expired` 報告も受け付ける）。端末は 409 を受けたら適用してはならない。それでも適用した端末の後続報告（`applying` 以降）は `unknown` からの遷移として記録する。受理済みの `received` と同じ `report_id` の再送は従来どおり `already_recorded`。
- **M3 #146 claim の任意 `applied_plan_revision_id`**: キーなし（旧クライアント）は上記どおり `current_plan_revision_id` で apply の重複を判定。キーあり（`null`＝未適用、UUID＝適用済み計画）のときは apply の重複判定だけをこの値で行い、apply 以外の action は常に `current_plan_revision_id`（承認範囲）と照合する。推奨は `current_plan_revision_id`＝直近 reconcile の `server_expected_plan_revision_id`、`applied_plan_revision_id`＝端末ジャーナルの適用済み計画。これで新しく承認された計画の task の `suspend_ai_changes` が端末の適用前にも配送される。値は重複配送の抑止にだけ使い、適用・品質の証拠にしない。未知の値は「異なる」扱い。
- **M3 #145 report の任意 `observed_profile_revision_ids`**: 1〜3件・重複なし・同端末かつ同車両に登録済み・sensor_kind ごとに1件まで。単数キーと併用時は単数が配列に含まれること。applied 報告は単数か配列の少なくとも一方が必須。エラー 422 `OBSERVED_PROFILE_REQUIRED`／`UNKNOWN_PROFILE_REVISION`／`OBSERVED_PROFILE_SENSOR_DUPLICATE`／`OBSERVED_PROFILE_MISMATCH`。M3 以降、単数キーも同車両の登録を要求する（従来は同端末のみ）。また単数キーだけの ECU 計画でも、quality は項目の sensor_kind・unit が計画と一致し同一 run 内でそろうことを要求する（安全側の厳格化。capability と profile の単位表記が異なると `unverifiable`）。
- `applied_plan_revision_id` がその計画と一致して配送されない apply は、期限まで `delivery=pending` のまま表示され、期限で `expired`（not_delivered）になる。
- reconcile は未解決 command があれば `action_required` を返し、自動再実行しない。S13-F から、リースが切れた command を claim と同じく `unknown` にする（`aligned` の後にだけ claim する端末でも、手動で終結できるようにするため）。場面ごとの報告と復旧は [復旧 v1](measurement_plan_recovery_v1.md)。
- `DELIVERABLE_ACTIONS` は `("suspend_ai_changes",)` のまま。`SIMULATED_ONLY_ACTIONS=("apply_measurement_plan",)` を別に定義。

## 5. DB（0006_measurement_plans、追加のみ）

`v1_measurement_plans`（計画メタ、更新・削除禁止トリガー）、`v1_plan_decisions`（approved/rejected/revoked、追記専用、approved/rejected は1件まで）、`v1_devices.plan_delivery_mode`（NULL=配送しない、`simulated` のみ許可）、`v1_plan_revisions` の task_id/revision_number/plan_payload 変更と削除を禁止するトリガー。計画本文は既存 `v1_plan_revisions.plan_payload`。

## 6. 範囲外・後続

- 実車への動的適用（独立安全条件・受入が必要。値を許す設定自体が無い）。
- Android の表示 preset 遠隔変更: 既存 wire v1 に表示設定の概念がないため今回は扱わない（Issue 候補: 「Android 表示 preset の Server 配信契約」。計測計画 payload とは独立させる）。Android repo は未変更。
- `delivery` は lease または report の証跡があるときだけ `delivered`。queued のまま取消/失効したものは `not_delivered`（PR #88 レビュー P2）。
- 参照（S2）との接続は統合後。現状 `quality` は `v1_values` を直接見る診断実装。
- MCP ツール化は S3-B（`list_plannable_parameters` / `submit_plan_draft` / `get_plan_status` の薄い adapter）。
- 残課題（P2、統括了承済み）: lease の `content_hash` は Server 側正規化（`store.digest`）の値で、Agent が独自に再計算する前提ではない／CLI `--operator` は自己申告（DB アクセス権＝管理者の信頼境界）／`simulated` は管理者ラベル／reconcile の `server_expected_plan_revision_id` は承認済み計画を示し端末の実適用とは別。
- 運用注意: 失効・フラグ変更・上書きで `unknown` になった apply lease は、端末の遅延 report が来るまで同端末の以後の claim（suspend 含む）を止める（既存の「自動再実行しない」設計どおり）。M3 以降は、操作者が端末の実状態を確認したうえで `resolve-unknown`（§3）で終結できる。
- `simulated` は管理者が付けるラベルであり、実端末との区別を技術的に証明するものではない。実端末IDに付けない運用が前提（受入 runbook に記載が必要）。
