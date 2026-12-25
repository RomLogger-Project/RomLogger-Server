# 管理 API v1 — 計測計画（W4-A、#128）

| 項目 | 内容 |
| --- | --- |
| 版 | v0.1（2026-12-21、W4-A） |
| 実装 | `product_v1/admin_api/routers/plans.py`（HTTP 層）、`product_v1/measurement/review.py`（一覧・詳細の読み取り） |
| 業務ルールの正本 | `product_v1/measurement/service.py`（下書き・検証・状態導出）、`product_v1/measurement/approval.py`（承認・却下・取消・模擬端末への配送登録）。[measurement_plan_v1.md](measurement_plan_v1.md) |
| 共通の境界 | [web_w1_w4_shared_contracts.md](web_w1_w4_shared_contracts.md) §3（認証・CSRF・エラー形式・監査）、[admin_api_v1.md](admin_api_v1.md)（W3-A） |
| 試験 | `tests/test_product_v1_admin_api_plans.py`（PG16＋生成 RSA 鍵＋模擬端末） |

## 1. 方針

- HTTP 層は本文を関数の引数に詰め替えるだけ。型・範囲・役割・車両範囲・状態・期限の判定はすべて `measurement` の既存関数が行い、`PlanError` を返す。管理 CLI・MCP と同じルールが適用される。
- 承認は **内容ハッシュ（SHA-256 16 進）の先頭 12 桁以上の復唱**（`confirm_hash`）が必須。Web UI は詳細画面に `confirm_hash` を表示してよいが、入力欄へ自動入力・自動送信してはならない（利用者が自分で入力する）。
- 編集は「既存の改訂を変更」ではなく、`base_plan_revision_id` を付けた新しい下書き（新しい不変改訂、別ハッシュ）を作る。同じタスク内の旧改訂は `superseded` になり承認できない。旧ハッシュで新改訂は承認できない。
- `issue` は配送を許可した端末（`plan_delivery_mode='simulated'`、歴史的な名前）にだけ登録でき、実際の配送には既存の `ROMLOGGER_ENABLE_COMMAND_CLAIM=true` と `ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY=true` の両方が要る（製品既定は無効。本番 Compose では `ROMLOGGER_PLAN_DELIVERY` で両方を切り替え、admin-api にも表示用に同じ値を渡す。#151）。端末を simulated にする操作は管理 API に出さず CLI のみ。
- MCP の権限・端末認証・承認ゲートは変更しない。MCP で作った下書きも同じ一覧に出て、Web で承認・却下できる。

## 2. 共通

- 認証：`require_owner`（W6-C 以降は [admin_api_v1](admin_api_v1.md) §1.2 の Web 署名 assertion＋`X-RomLogger-Admin-Client`）。呼び出し主体は `web:<user_id>`（W6 以前の記録は `access:<sub>`、どちらも origin `web_admin`）、役割は reader/planner/approver/admin、車両は DB の全車両。
- 変更系は POST のみ、`Content-Type: application/json` 必須（それ以外は 415）。本文は JSON オブジェクト、64 KiB まで（`Content-Length` と読み込み中の両方で打ち切り、超過は 422 `limit_exceeded`）、**未知のキーは 422**。GET は状態を変えない。全応答 `Cache-Control: no-store`、CORS なし。
- 識別子はパス・クエリ・本文とも UUID 文字列。不正形式は 422 `invalid_argument`。存在しない計画・車両は 404（他車両との区別をしない）。
- 作成者・判断者は全文を返さない：`{"origin": "mcp"|"web_admin"|"cli"|"other", "hint": "<sha256 先頭12桁>"}`。

### エラー

```json
{"error": {"code": "conflict", "message": "Only a current, unexpired draft can be approved",
           "details": {"state": "approved"}}}
```

| `PlanError.code` | HTTP | 主な場面 |
| --- | --- | --- |
| `invalid_argument` / `limit_exceeded` | 422 | 形式・範囲・未知キー・復唱不一致・`confirm_hash` 欠落 |
| `not_found` | 404 | 計画・車両・端末が無い／範囲外 |
| `forbidden` | 403 | 役割不足（オーナーでは通常起きない） |
| `conflict` | 409 | 状態遷移不可（重複承認、却下済み、期限切れ、検証失敗、未検証項目の未承諾、simulated でない端末、同じ端末への重複登録） |
| `unavailable` | 503 | DB 接続不可 |

`details` は `PlanError` の安全な詳細（状態名、問題コード、パラメータ ID）だけ。SQL・トークン・位置値・JWT・ハッシュの復唱値は含めない。認証の 401/403 と 415 は共有契約の形式（`details` なし）。

## 3. エンドポイント

### GET `/admin/v1/vehicles/{vehicle_id}/plannable-parameters?sensor_kind=ecu|gnss|imu`

`service.list_plannable_parameters` の結果そのまま。`parameters[]` は `parameter_id`・`name`・`unit`・`sensor_kind`・`availability`（`verified_readable` / `possibly_supported` / `unsupported` / `defined` 等）・`verified`（`verified_readable` のときだけ true）・`max_rate_hz`。`limits`、`capability_snapshot_id`（無ければ null）。**`verified=false` を「対応」と表示しない**。GNSS/IMU は定義済みでも端末が提供する根拠が無いため常に `verified=false`。

### GET `/admin/v1/plans?vehicle_id=&state=&limit=`

- `state`：`draft`・`approved`・`rejected`・`revoked`・`expired`・`superseded`、または別名 `pending`（＝承認待ちの現行下書き `draft`）。省略で全状態。
- `limit`：1〜100（既定 50）。新しい順。状態は保存事実から `service.plan_state` で導出し、その後で絞り込む。
- 応答：`{"plans": [...], "truncated": bool}`。`truncated=true` は件数上限に達した（または走査上限 1000 件を超えた）ことを示す。

一覧項目：`plan_revision_id`、`task_id`、`vehicle_id`、`vehicle_display_name`、`revision_number`、`state`、`approval_state`（`pending`/`approved`/`rejected`/`revoked`/`expired`）、`purpose`、`parameter_count`、`validation_ok`、`content_hash`、`base_plan_revision_id`、`created_by`、`created_at`、`draft_expires_at`、`approval_expires_at`、`available_actions`。

### GET `/admin/v1/plans/{plan_revision_id}`

`approval.show_plan`（`get_plan_status` ＋ `vehicle_id` ＋ `confirm_hash`）に次を加えたもの。

| キー | 内容 |
| --- | --- |
| `confirm_hash` | 内容ハッシュ先頭 12 桁（画面表示用。自動入力に使わない） |
| `parameters` | 計画の項目（`parameter_id`・`name`・`unit`・`sensor_kind`・`rate_hz`）と、計画の作成時に検証した能力情報での `availability`・`verified`（意味は plannable-parameters と同じ。保存した計画とハッシュには含まれない） |
| `validation` | `{"ok", "problems": [{"severity": "error"|"warning", "code", ...}]}`。`UNVERIFIED_CAPABILITY` は warning で、承認時に `accept_unverified: true` が必要 |
| `base` | 変更元 `{"plan_revision_id", "parameters"}`（変更前後の比較用）。無ければ null |
| `task_revisions` | 同じタスクの改訂一覧（番号順） |
| `history` | 判断履歴 `[{"decision": "approved"|"rejected"|"revoked", "decided_at", "decided_by", "reason", "approval_expires_at"}]` |
| `approval` | `{"state", "approval_scope_id", "expires_at"}` |
| `commands[]` | 配送登録ごとの `stages`：`accepted`（承認）／`delivery`（`pending`・`leased`・`delivered`・`not_delivered`）／`application`（端末の報告：`not_started`・`received`・`applying`・`applied_unverified`・`verified`・`failed`…）／`quality`（Server 側の観測確認：`not_applicable`・`awaiting_observations`・`observed`・`unverifiable`、合成データは `synthetic: true`）。**承認・配送待ち・端末 ACK・適用・観測は別物として表示する** |
| `delivery` | `simulated_devices`（この車両で simulated かつ未失効の端末）、`command_claim_enabled`、`simulated_delivery_enabled`（Server の現在のフラグ）。`simulated` は歴史的な名前で「計画配送を許可した端末」を指す（#151）。以前の `real_vehicle_delivery` は廃止 |
| `outcome` | 最新の配送の要約（[measurement_plan_v1 §0](measurement_plan_v1.md)）。`waiting_for_recording` は、次の記録で ECU の値が届くまで配送を待っている |
| `available_actions` | 現在成功しうる操作（`approve`・`reject`・`issue`・`revoke` の部分集合）。UI のボタン表示用のヒントで、実際の可否は各 POST が行ロック下で再判定する |

### POST `/admin/v1/plans/apply` — 計測を変更する（200、#154）

`{"vehicle_id", "purpose", "parameters": [{"parameter_id", "rate_hz"}], "device_id": null, "expires_in_seconds": 900}`（後の2つは省略可。期限の省略時は、ECU を計測中なら900秒、それ以外は86400秒）。検証と配送登録を1回で行う。結果は [measurement_plan_v1 §0](measurement_plan_v1.md) ＋ `audit_recorded`。技術的に受け付けられないときも 200 で `accepted: false`。監査の操作名は `plan.apply`。直接要求の `history[].decided_by` には `"automatic": true` が付く。

### POST `/admin/v1/plans` — 下書き作成（201）

```json
{"vehicle_id": "…", "purpose": "1〜500文字",
 "parameters": [{"parameter_id": "P8", "rate_hz": 5}, {"parameter_id": "P13", "rate_hz": null}],
 "base_plan_revision_id": null, "expires_in_seconds": 3600}
```

`service.create_plan_draft` の結果（`state: "draft"`、`content_hash`、`validation`、`approval: {"required": true, "state": "pending"}`）＋`audit_recorded`。検証エラーがあっても下書きは保存され `validation.ok=false`（承認不可、却下は可）。`expires_in_seconds` は 60〜604800（既定 3600、整数のみ）。

### POST `/admin/v1/plans/{id}/approve`

```json
{"confirm_hash": "0123456789ab", "approval_seconds": 3600, "accept_unverified": false, "reason": null}
```

`approval.approve_plan`。`confirm_hash` 必須（12 文字以上、大文字小文字は区別しない）。現行・未期限切れ・検証 OK の下書きだけ承認でき、承認時点の能力で再検証する。`approval_seconds` 60〜86400。同じ車両の既存 active タスクは完了扱いになる（未解決の安全コマンドがあれば 409）。応答 `state: "approved"`、`approval_scope_id`、`expires_at`、`accepted_unverified_parameter_ids`、`previous_plan_revision_id`、`audit_recorded`。

### POST `/admin/v1/plans/{id}/reject` — `{"reason": null}`

`approval.reject_plan`。下書きまたは期限切れ下書き（未承認）だけ。応答 `state: "rejected"`。

### POST `/admin/v1/plans/{id}/revoke` — `{"reason": null}`

`approval.revoke_approval`。承認済み（未取消）だけ。キュー中の配送登録は取消、リース済みは次回 claim で UNKNOWN。端末が動作しなかったことは主張しない。応答 `state: "revoked"`、`cancelled_command_ids`。

### POST `/admin/v1/plans/{id}/issue` — 配送を許可した端末のみ

```json
{"device_id": "…", "expires_in_seconds": 900, "expected_profile_revision_id": null}
```

`approval.issue_apply_command`。承認中の計画を、同じ車両の、配送を許可した端末（`simulated`）1 台に 1 件登録する（重複は 409）。一度も端末へ渡らず期限切れになった登録は `expired` に閉じ、承認中なら再登録できる（#151）。応答 `status: "queued"` は **配送待ち**であり、配送・適用ではない。

`reason` は全 POST で任意、500 文字以内（空白は正規化）。

## 4. 監査

変更系（`plan.draft`・`plan.approve`・`plan.reject`・`plan.revoke`・`plan.issue`）は、操作の後に W3-A の `admin_api.audit.record_new(principal, action, "plan_revision", plan_revision_id, result)`（自前トランザクション）を呼ぶ。`result` は `ok` または `denied:<PlanError.code>`。下書き作成の拒否は対象 ID が未確定のため `base_plan_revision_id`（無ければ null）を対象にする。ハッシュの復唱値・JWT・メールアドレスは渡さない。計画表自体にも `created_by`／`decided_by`／`approved_by` が同じトランザクションで残る（正本の監査）。

監査の書き込みは計画操作の確定後の別トランザクションで、失敗しても確定済みの結果を隠さず `audit_recorded: false` を返す（W3 ルーターは監査失敗を 500 `audit_failed` にするが、計画の承認は確定済みなので 500 にすると利用者が再試行して 409 になり状態を誤認しやすいため、W4 は成功＋`audit_recorded: false` とする）。`audit.py` が未統合のブランチでも常に `false`。本文検査で HTTP 層が先に返す 422（`confirm_hash` 欠落、`accept_unverified` が真偽値でない、未知キー、JSON 不正）は監査しない。

## 5. DB 権限（`romlogger_admin`、W3-A が `db_roles.py` に設定）

| 表 | 権限 |
| --- | --- |
| `v1_capability_snapshots`、`v1_capability_parameters`、`v1_profile_revisions`、`v1_command_reports`、`v1_records`、`v1_values` | SELECT |
| `v1_devices` | SELECT（`device_id`・`vehicle_id`・`revoked_at`・`plan_delivery_mode`）。`plan_delivery_mode` の UPDATE なし |
| `v1_plan_revisions`、`v1_measurement_plans`、`v1_plan_decisions` | SELECT, INSERT（不変表） |
| `v1_tasks` | SELECT, INSERT, UPDATE(state) |
| `v1_approval_scopes` | SELECT, INSERT, UPDATE(revoked_at) |
| `v1_command_requests` | SELECT, INSERT, UPDATE(status, updated_at) |
| `v1_vehicles` | SELECT＋列 UPDATE（`SELECT … FOR UPDATE` の行ロックに必要） |

migration `0010_*` は作らない（既存 0006 の表と関数で足りる）。

## 6. 範囲外・未検証

- 実端末・実 Android・実車での配送の確認。模擬端末とフラグを有効にした隔離試験だけで確認。
- 端末の simulated 切替、計画の物理削除、承認の自動化。
- 計画一覧のカーソル式ページング（v0.1 は `limit` と `truncated` のみ）。
