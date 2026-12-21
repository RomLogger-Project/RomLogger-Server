# 管理 API 契約 v1 — 車両・端末・ペアリング（admin_api_v1）

| 項目 | 内容 |
| --- | --- |
| 契約版 | **0.1**（2026-12-21、W3-A。W3-B が mock で使えるよう先行確定。実装で変わる場合は版を上げて差分を §9 に書く） |
| 対象 | [Server #129](https://github.com/zawa356/RomRaiderServer/issues/129)（W3）。計測計画は別文書 `admin_api_v1_plans.md`（W4-A） |
| 共通規則 | [Web Console W1〜W4 共有契約](web_w1_w4_shared_contracts.md) §3（認証・CSRF・エラー形式・監査）。この文書はその上に W3 のエンドポイントを定める |
| 実装 | `product_v1/admin_api/routers/{vehicles,devices,enrollment}.py`、監査 `product_v1/admin_api/audit.py`、migration `0009_admin_audit` |
| 業務ルール | 既存 `product_v1.enrollment`（#101、[device_enrollment_v1](device_enrollment_v1.md)）と `product_v1.credentials` をそのまま呼ぶ。HTTP 層で有効期限・単回使用・失効の規則を再実装しない |

値（UUID・コード・日時）はすべて合成値。実環境の URL・メールアドレスは載せない。

## 1. 共通

- ベースパス `/admin/v1`。Web からは `/api/admin/{path}` 経由（Web backend が転送、共有契約 §4）。
- すべてのリクエストに `Cf-Access-Jwt-Assertion`（Access JWT）と `X-RomLogger-Admin-Client`（内部トークン）が必要。無い・不正は 401、オーナー以外は 403。
- 変更系は **POST + `Content-Type: application/json`** だけ（違えば 415）。本文が要らない操作も `{}` を送る。GET は状態を変えない。
- 本文の未知フィールドは 422（`extra=forbid`）。
- 全応答 `Cache-Control: no-store`。日時は ISO 8601（UTC オフセット付き）。ID は UUID 文字列。
- 車両 ID・端末 ID をユーザーに入力させない（一覧から選ぶ）。車両の新規 ID はサーバーが採番する。

### 1.1 エラー

```json
{"error": {"code": "not_found", "message": "車両が見つかりません"}}
```

| HTTP | code | 意味 |
| --- | --- | --- |
| 401 | `unauthorized` | JWT・内部トークンが無い／不正 |
| 403 | `forbidden` | オーナー以外 |
| 404 | `not_found` | 対象が無い（車両・端末） |
| 409 | `conflict` | 状態が操作を許さない（例：確認 ID の不一致） |
| 415 | `unsupported_media_type` | 変更系で JSON 以外 |
| 422 | `invalid_request` | 入力値の検証エラー（`message` に項目名。値そのものは含めない） |
| 500 | `audit_failed` | 操作は完了したが監査記録に失敗（§8） |
| 503 | `enrollment_unavailable` | Server に `ROMLOGGER_ENROLLMENT_SECRET` が無くペアリング無効 |
| 503 | `db_unavailable` | DB に接続できない |

メッセージに秘密値・ペアリングコード・トークン・JWT・メールアドレスを含めない。

## 2. GET /admin/v1/me

認証確認と機能の可否。

```json
{"subject_hint": "3f2a9c0d1b7e", "roles": ["admin", "approver", "planner", "reader"],
 "vehicle_count": 1, "features": {"enrollment": true}}
```

- `subject_hint`：Access の `sub` の SHA-256 先頭 12 桁（表示用。メールアドレスは返さない）。
- `features.enrollment`：false ならペアリングコード発行 UI を無効にする（Server にペアリング用秘密が無い）。

## 3. 車両

### 3.1 GET /admin/v1/vehicles

```json
{"vehicles": [{
  "vehicle_id": "6f1c3c5e-0000-4000-8000-000000000001",
  "display_name": "合成テスト車両",
  "created_at": "2026-12-21T01:00:00+00:00",
  "devices": {"active": 1, "revoked": 1},
  "last_received_at": "2026-12-21T01:05:00+00:00",
  "pending_code": {"enrollment_id": "…", "expires_at": "2026-12-21T01:10:00+00:00"}
}]}
```

- 並び順：`display_name`、`vehicle_id`。
- `last_received_at`：その車両で最後に受信したレコード（`v1_records.received_at`、端末を問わない）。無ければ null（0 や推定値で埋めない）。UI では単に「最終受信」とせず「車両の最終データ受信」など車両単位と分かる表示にする。
- `pending_code`：未使用・未取消・期限内のコードがあればその ID と期限（コード値は返さない）。無ければ null。

### 3.2 GET /admin/v1/vehicles/{vehicle_id}

3.1 の 1 件と同じ形。無ければ 404。

### 3.3 POST /admin/v1/vehicles

```json
{"display_name": "合成テスト車両"}
```

- `display_name`：前後空白を除いて 1〜80 文字。制御文字は 422。重複は許す（ID で区別する）。
- 201 で 3.1 の 1 件を返す（`devices` は 0/0、`last_received_at`・`pending_code` は null）。
- 監査 `vehicle.create`。

### 3.4 POST /admin/v1/vehicles/{vehicle_id}/display-name

```json
{"display_name": "新しい表示名"}
```

- 表示名だけ変更できる（ID・作成日時・履歴は変わらない）。200 で 3.1 の 1 件。監査 `vehicle.rename`。
- 車両の削除 API は無い。

## 4. 端末

### 4.1 GET /admin/v1/devices?vehicle_id=&state=

- `vehicle_id`（任意）：指定した車両の端末だけ。存在しない車両は 404。
- `state`（任意）：`active` / `revoked` / `all`（既定 `all`）。

```json
{"devices": [{
  "device_id": "9d0e…", "vehicle_id": "6f1c…", "vehicle_display_name": "合成テスト車両",
  "state": "active", "created_at": "…", "revoked_at": null,
  "last_status_at": "…", "last_run_at": "…", "plan_delivery": "disabled"
}]}
```

- 並び順：`state`（active が先）、`created_at` 新しい順。
- `last_status_at`：その端末から最後に端末状態（`v1_device_status`）を受信した時刻。`last_run_at`：その端末が最後に走行（`v1_runs`）を開始登録した時刻。無ければ null。
- 端末単位の「最後のデータ受信時刻」は提供しない（`v1_records` に端末の索引が無く、大きな表を走査するため）。UI では「最終受信」と書かず、「最終状態報告」「最終走行開始」のように意味が分かる表示にする。車両単位のデータ受信は 3.1 の `last_received_at`。
- `plan_delivery`：`disabled`（既定、計画を配送しない）か `simulated`（模擬端末）。切替は管理 API に出さない（CLI のみ）。
- トークンやそのハッシュは返さない。手動トークン生成 API も無い。

### 4.2 POST /admin/v1/devices/{device_id}/revoke

```json
{"confirm_device_id": "9d0e…"}
```

- 確認ダイアログの代わりにサーバーでも確認する：`confirm_device_id` がパスの ID と一致しなければ 409 `conflict`。
- 既存 `credentials.revoke_device` を呼ぶ。失効は恒久で、以後その端末トークンの `/api/agent/v1/*` は 401。データは削除しない。
- 何度呼んでも 200（2 回目以降は `newly_revoked: false`）。存在しない端末は 404。

```json
{"device_id": "9d0e…", "vehicle_id": "6f1c…", "state": "revoked",
 "newly_revoked": true, "revoked_at": "…"}
```

- 監査 `device.revoke`。再登録は新しいペアリングコードの発行（§5.1）で行う。

## 5. ペアリングコード

### 5.1 POST /admin/v1/enrollment-codes

```json
{"vehicle_id": "6f1c…", "ttl_seconds": 300}
```

- `ttl_seconds`（任意、既定 300）：60〜900。範囲外は 422。
- 同じ車両の未使用コードは発行時に自動で取消される（既存ルール）。
- 201。**コード平文はこの応答に 1 回だけ**含まれる。保存・再表示・ログ出力はしない。UI は閉じたら消す。

```json
{"enrollment_id": "…", "vehicle_id": "6f1c…", "vehicle_display_name": "合成テスト車両",
 "pairing_code": "01234567", "pairing_code_display": "0123-4567",
 "expires_at": "2026-12-21T01:10:00+00:00",
 "warning": "Shown once. …"}
```

- 存在しない車両は 404、ペアリング無効は 503 `enrollment_unavailable`。監査 `enrollment_code.issue`（コードは記録しない）。

### 5.2 GET /admin/v1/vehicles/{vehicle_id}/enrollment-codes?limit=

最近のコードの状態（既存 `enrollment.vehicle_status`）。`limit` 1〜100、既定 10。コード値は返さない。

```json
{"vehicle_id": "6f1c…", "vehicle_display_name": "合成テスト車両", "codes": [{
  "enrollment_id": "…", "state": "pending",
  "created_at": "…", "expires_at": "…", "consumed_at": null, "revoked_at": null,
  "device_id": null, "device_state": null
}]}
```

- `state`：`pending`（有効）/ `consumed`（使用済み）/ `revoked`（取消済み）/ `expired`（期限切れ）。
- `device_state`：使用済みコードで作られた端末の `active` / `revoked`。

### 5.3 POST /admin/v1/vehicles/{vehicle_id}/enrollment-codes/revoke

本文 `{}`。その車両の有効なコードをすべて取消す。

```json
{"vehicle_id": "6f1c…", "revoked_codes": 1}
```

- 有効なコードが無くても 200（`revoked_codes: 0`）。監査 `enrollment_code.revoke_pending`。

## 6. 端末側から見た結果（既存契約のまま）

- コードの交換は既存の `POST /api/agent/v1/enrollment/exchange`（[device_enrollment_v1](device_enrollment_v1.md)）。期限切れ・使用済み・取消済みは区別せず 400 `ENROLLMENT_CODE_REJECTED`、レート制限 429。
- 失効した端末のトークンは既存 API で 401。

## 7. DB ロール `romlogger_admin`

管理 API は専用ロールで接続する（`product_v1/db_roles.py`、`--admin-role`、既定 `romlogger_admin`、パスワード `ROMLOGGER_ADMIN_DB_PASSWORD`）。app/mcp/owner とは別。

- 読まない列：`v1_devices.token_sha256`、`v1_enrollment_codes.code_hmac`（列単位 SELECT で除外）。MCP 権限表（`v1_mcp_*`）・`v1_reconciliations`・PoC 表には権限なし。
- 書く列：`v1_vehicles`（INSERT、UPDATE は `display_name` のみ）、`v1_devices.revoked_at`、`v1_enrollment_codes`（INSERT、UPDATE は `revoked_at` のみ）、`v1_enrollment_attempts`（1 日より古い計数の DELETE のみ。既存の発行処理が掃除する）、`v1_admin_audit`（INSERT のみ。SELECT/UPDATE/DELETE なし）。
- 計測計画（W4-A）に必要な権限も同じロールに入れる（`admin_api_v1_plans.md`）。
- ロールは `ROMLOGGER_ADMIN_DB_PASSWORD` を設定して `db_roles apply` したときだけ作られる。未設定の既存本番 Compose（app/mcp のみ）の動作は変わらない。ロールが存在すれば `check` が差分を検査する（出力 `admin_role: checked / absent`）。
- 導入：`python -m product_v1.migrate upgrade` → `ROMLOGGER_ADMIN_DB_PASSWORD=<24文字以上> python -m product_v1.db_roles apply`（owner の `DATABASE_URL` で実行）。管理 API コンテナの `DATABASE_URL` は `romlogger_admin` の URL にする。
- 撤去（rollback）：管理 API を停止し、owner で `REVOKE ALL ON ALL TABLES IN SCHEMA public FROM romlogger_admin; DROP OWNED BY romlogger_admin; DROP ROLE romlogger_admin;`。`v1_admin_audit` 表は監査履歴として残す（0009 の downgrade は拒否する）。残しても取り込み・MCP に影響しない。
- 注意：ロールはクラスター共通。同じクラスターの別 DB で既定名 `romlogger_admin` が存在すると、その DB の `check` でも検査対象になる（試験では一意の名前を `--admin-role` で渡す）。

## 8. 監査（`v1_admin_audit`、migration 0009）

| 列 | 内容 |
| --- | --- |
| `audit_id` | UUID |
| `at` | 時刻（DB の now()） |
| `subject_sha256` | Access `sub` の SHA-256（メールアドレスは記録しない） |
| `action` | `vehicle.create` / `vehicle.rename` / `device.revoke` / `enrollment_code.issue` / `enrollment_code.revoke_pending`（W4 は `plan.*`） |
| `target_kind` / `target_id` | `vehicle` / `device` / `plan_revision` 等と ID |
| `result` | `ok` または `denied:<code>` / `error:<code>` |

- 認証済みの変更操作だけを記録する（GET は記録しない）。コード・トークン・JWT・メールアドレス・表示名は記録しない。
- 行は変更・削除できない（トリガー）。管理ロールは INSERT のみ。
- 記録は業務処理の後に別トランザクションで行う。記録に失敗したら 500 `audit_failed` を返す（操作自体は完了している可能性がある。冪等な操作なので状態を確認して再実行する）。

## 9. 版の履歴

- 0.1（2026-12-21）：初版。
