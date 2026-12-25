# 管理 API 契約 v1 — 車両・端末・ペアリング（admin_api_v1）

| 項目 | 内容 |
| --- | --- |
| 契約版 | **0.6**（2026-12-25。版の履歴は §11。0.3 は 2026-12-22、#164：§3.5 を追加。0.2 は W6-C：認証を §1.2 へ置換。0.1 は W3-A。W3-B が mock で使えるよう先行確定。実装で変わる場合は版を上げて差分を §9 に書く） |
| 対象 | [Server #129](https://github.com/RomLogger-Project/RomLogger-Server/issues/129)（W3）。計測計画は別文書 `admin_api_v1_plans.md`（W4-A） |
| 共通規則 | [Web Console W1〜W4 共有契約](web_w1_w4_shared_contracts.md) §3（エラー形式・監査）。**認証は 0.2 から [Web 認証 共有契約 v1](web_auth_v1.md) §6（Web 署名の内部 assertion、本書 §1.2）**。この文書はその上に W3 のエンドポイントを定める |
| 実装 | `product_v1/admin_api/routers/{vehicles,devices,enrollment,logger_definition}.py`、監査 `product_v1/admin_api/audit.py`、migration `0009_admin_audit` |
| 業務ルール | 既存 `product_v1.enrollment`（#101、[device_enrollment_v1](device_enrollment_v1.md)）と `product_v1.credentials` をそのまま呼ぶ。HTTP 層で有効期限・単回使用・失効の規則を再実装しない |

値（UUID・コード・日時）はすべて合成値。実環境の URL・メールアドレスは載せない。

## 1. 共通

- ベースパス `/admin/v1`。Web からは `/api/admin/{path}` 経由（Web backend が転送、共有契約 §4）。
- すべてのリクエストに `X-RomLogger-Admin-Client`（内部トークン）と `X-RomLogger-Admin-Assertion`（Web が署名した owner assertion、§1.2）が必要。無い・不正は 401、オーナー以外は、管理している車両が無ければ 403（0.6、[車両ごとの権限](vehicle_access_v1.md)）。Cloudflare Access の JWT・メール・役割ヘッダーは読まない。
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
| 401 | `unauthorized` | assertion・内部トークンが無い／不正（署名・claim・期限・メソッド/パス不一致・再利用） |
| 403 | `forbidden` | オーナーだけの操作、または管理している車両が無い |
| 404 | `not_found` | 対象が無い（車両・端末） |
| 409 | `conflict` | 状態が操作を許さない（例：確認 ID の不一致） |
| 415 | `unsupported_media_type` | 変更系で JSON 以外 |
| 422 | `invalid_request` | 入力値の検証エラー（`message` に項目名。値そのものは含めない） |
| 500 | `audit_failed` | 操作は完了したが監査記録に失敗（§8） |
| 503 | `enrollment_unavailable` | Server に `ROMLOGGER_ENROLLMENT_SECRET` が無くペアリング無効 |
| 503 | `db_unavailable` | DB に接続できない |

メッセージに秘密値・ペアリングコード・トークン・JWT・メールアドレスを含めない。

### 1.2 認証：Web 署名の内部 assertion（0.2、W6-C #140）

Web Console が自分のログイン（local パスワード／OIDC、[web_auth_v1](web_auth_v1.md) §2〜5）で認証し、
ログイン中の principal について、auth store 上の役割を入れ、転送 1 回ごとに新しい assertion を署名して送る。

| 項目 | 値 |
| --- | --- |
| ヘッダー | `X-RomLogger-Admin-Client: <内部トークン>` ＋ `X-RomLogger-Admin-Assertion: <JWT>` |
| 署名 | HS256 のみ（`alg` が HS256 以外・`none` は拒否）。鍵 `ROMLOGGER_ADMIN_WEB_ASSERTION_KEY`（admin-api）＝`WEB_ADMIN_ASSERTION_KEY`（Web）、32 バイト以上、内部トークン・MCP/OIDC/セッション用の鍵と別の値 |
| 必須 claim | `iss="romlogger-web"`、`aud="romlogger-admin-api"`（単一値）、`sub="web:<user_id>"`、`role`、`amr`（`["pwd"]` または `["oidc"]`、空でない配列）、`iat`、`exp`、`jti`、`htm`、`htu` |
| 時刻 | `exp - iat ≤ 120` 秒（Web は 60 秒で発行）、leeway 30 秒、`iat` が未来 30 秒超なら拒否 |
| 用途の限定 | `htm` = 実リクエストのメソッド、`htu` = 実リクエストのパス（`/admin/v1/...`、クエリなし）。別ルート・別メソッドへの流用は 401 |
| 再利用 | 同じ `jti` は有効期間内に 1 回だけ（admin-api プロセス内のメモリ）。2 回目は 401 |
| 役割 | `role == "owner"` は全車両。それ以外は `v1_vehicle_access` で管理者になっている車両だけで、無ければ 403。オーナーだけの操作は §8・§9 と車両の削除・復元（0.6）。以下はオーナーの場合：admin-api 内の役割は従来どおり reader/planner/approver/admin、車両は DB の全車両 |
| 呼び出し主体 | `Principal.subject = sub`（`web:<user_id>`）。監査は SHA-256、`/me` の `subject_hint` は SHA-256 先頭 12 桁 |
| 起動 | `ROMLOGGER_ADMIN_API_ENABLED=true`、内部トークン（32 バイト以上）、assertion 鍵（32 バイト以上・内部トークンと異なる）が揃わなければ起動しない（fail closed） |

`/healthz` は従来どおり内部トークンだけ（利用者データなし）。

**脅威モデル**

- 鍵を持つのは Web と admin-api だけ（同じ `.env.production` または `*_FILE`、Git 管理外）。ブラウザには鍵も assertion も渡らない。Web はブラウザから来た `X-RomLogger-Admin-*`・`Cf-Access-Jwt-Assertion`・Cookie を転送せず、毎回ヘッダーを組み立て直す。
- admin-api はネットワーク内部だけ（ポート非公開）。仮に到達できても、内部トークンと有効な assertion の両方が無ければ 401。内部トークンだけ（漏えい・推測）では管理操作できない。
- owner 判定の正本は Web の auth store。admin-api は署名済み `role` を信頼する。したがって **Web 自体が侵害されると（鍵と内部トークンを読めるため）管理操作も可能**。これは Web が利用者認証を担う構成上受け入れる残余リスクで、緩和は Web の最小権限（製品 DB は読み取りロールのみ、書き込み資格・Docker socket・owner DB URL を持たない）、短い有効期限、`htm/htu` 束縛、`jti` 再利用拒否、監査（`subject_sha256`）。
- admin-api が侵害された場合、鍵で任意の assertion を作れるが、admin-api は元々 `romlogger_admin` ロールの権限を持つため権限は増えない。鍵は Web のセッション・OIDC・MCP の検証には使わないので、他の面へ波及しない。
- owner・メール・役割を表す単なるヘッダー（`Cf-Access-Authenticated-User-Email` 等）は、経路上の誰でも付けられ、Web を経由しない直接到達や設定ミスのプロキシで偽装できるため信用しない。署名で `role`・用途・期限を束縛した assertion だけを根拠にする。
- 再利用キャッシュはプロセス内のメモリ。admin-api を複数プロセスで動かす場合は各プロセスが独立して判定する（有効期限 ≤ 120 秒＋`htm/htu` 束縛で影響は限定）。再起動でキャッシュは消えるが、期限内の盗用には内部ネットワークへの到達と内部トークンが別途必要。
- Cloudflare Access は Web の外側の任意の層として使える（admin-api は関与しない）。0.1 の Access 専用構成（`ROMLOGGER_ADMIN_ACCESS_*`、`ROMLOGGER_ADMIN_OWNER_EMAILS`）は未公開だったため互換モードとして残さない。これらの変数は読まれず、設定しても起動条件を満たさない。

## 2. GET /admin/v1/me

認証確認と機能の可否。

```json
{"subject_hint": "3f2a9c0d1b7e", "roles": ["admin", "approver", "planner", "reader"],
 "vehicle_count": 1, "features": {"enrollment": true}}
```

- `subject_hint`：assertion の `sub`（`web:<user_id>`）の SHA-256 先頭 12 桁（表示用。ユーザー名・メールアドレスは返さない）。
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

### 3.4.1 車両の削除と復元（0.5）

削除は一覧から外すだけで、記録・計画・AI の付与は残る。外した車両は、この API の一覧と各操作（404）、Web の画面、MCP から見えなくなる。

| API | 内容 |
| --- | --- |
| `POST /admin/v1/vehicles/{vehicle_id}/remove` | 本文 `{"confirm_vehicle_id": "<同じID>"}`（不一致は 409）。未使用のペアリングコードを取り消し、有効な端末をすべて失効させ、車両を外す（1トランザクション）。200 で `{"vehicle_id", "removed_at", "revoked_devices", "revoked_codes"}`。外し済みは 404。監査 `vehicle.remove` |
| `GET /admin/v1/vehicles/removed` | 外した車両を新しい順に返す。`{"vehicles": [{"vehicle_id", "display_name", "created_at", "removed_at", "last_received_at"}]}` |
| `POST /admin/v1/vehicles/{vehicle_id}/restore` | 本文 `{}`。一覧へ戻し、200 で 3.1 の 1 件。外していない車両は 404。監査 `vehicle.restore`。**端末の失効は戻らない**ので、ペアリングし直す |

- 失効した端末からの送信は 401 になり、端末に残っている未送信のデータは受け取れない。

### 3.5 ロガー定義XML（0.3、#164）

`GET`／`POST /admin/v1/vehicles/{vehicle_id}/logger-definition`、`POST …/logger-definition/remove`。本文・応答・拒否コードの正本は [ロガー定義XMLの登録と配送 v1 §4](logger_definition_delivery_v1.md)。

- 登録の経路だけ本文上限が 12 MiB（ほかは 64 KiB のまま）。Web の中継も同じ経路だけ同じ上限にする。超過は 413。
- 応答に定義の本文は含めない。監査 `logger_definition.register`・`logger_definition.remove`。

## 4. 端末

### 4.1 GET /admin/v1/devices?vehicle_id=&state=

- `vehicle_id`（任意）：指定した車両の端末だけ。存在しない車両は 404。
- `state`（任意）：`active` / `revoked` / `all`（既定 `all`）。

```json
{"devices": [{
  "device_id": "9d0e…", "vehicle_id": "6f1c…", "vehicle_display_name": "合成テスト車両",
  "display_name": "車載スマホ", "state": "active", "created_at": "…", "revoked_at": null,
  "last_status_at": "…", "last_run_at": "…", "plan_delivery": "disabled"
}]}
```

- `display_name`：端末名（4.4）。未登録は null。
- 並び順：`state`（active が先）、`created_at` 新しい順。
- `last_status_at`：その端末から最後に端末状態（`v1_device_status`）を受信した時刻。`last_run_at`：その端末が最後に走行（`v1_runs`）を開始登録した時刻。無ければ null。
- 端末単位の「最後のデータ受信時刻」は提供しない（`v1_records` に端末の索引が無く、大きな表を走査するため）。UI では「最終受信」と書かず、「最終状態報告」「最終走行開始」のように意味が分かる表示にする。車両単位のデータ受信は 3.1 の `last_received_at`。
- `plan_delivery`：`disabled`（既定、計画を配送しない）か `simulated`（計画配送を許可した端末。歴史的な名前で、データが合成という意味ではない。#151）。切替は管理 API に出さない（CLI のみ）。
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

### 4.3 POST /admin/v1/devices/{device_id}/remote-changes（0.4）

本文 `{"allowed": true}`。計測項目・表示・記録開始の指示を受け取る端末を決める（CLI の端末許可と同じ値）。200 `{"device_id","allowed"}`、端末がなければ 404。監査 `device.remote_changes`。サーバー全体のスイッチ（§8 `plan_delivery`）もオンのときだけ届く。

### 4.4 POST /admin/v1/devices/{device_id}/display-name（0.5）

本文 `{"display_name": "車載スマホ"}`。端末名を付ける・変える。`null` で消す。文字の規則は車両の表示名（3.2）と同じ。失効した端末にも付けられる。200 `{"device_id","display_name"}`、端末がなければ 404。監査 `device.rename`。端末のホスト名は自動では取得しない。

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

- 読まない列：`v1_devices.token_sha256`、`v1_enrollment_codes.code_hmac`（列単位 SELECT で除外）。`v1_reconciliations`・PoC 表には権限なし。
- 0016 から：`v1_server_settings`（SELECT・INSERT・UPDATE）、MCP の付与表（`v1_mcp_subjects` は追加と `label`・`disabled_at` の更新、役割と車両の付与は追加と削除、`v1_mcp_grant_audit` は INSERT だけ）、`v1_devices.plan_delivery_mode` の UPDATE。
- 書く列：`v1_vehicles`（INSERT、UPDATE は `display_name` のみ）、`v1_devices.revoked_at`、`v1_enrollment_codes`（INSERT、UPDATE は `revoked_at` のみ）、`v1_enrollment_attempts`（1 日より古い計数の DELETE のみ。既存の発行処理が掃除する）、`v1_admin_audit`（INSERT のみ。SELECT/UPDATE/DELETE なし）。
- `v1_logger_definitions`（#164）は登録・削除と、本文以外の列の読取りだけ。本文は読めない。
- 計測計画（W4-A）に必要な権限も同じロールに入れる（`admin_api_v1_plans.md`）。
- ロールは `ROMLOGGER_ADMIN_DB_PASSWORD` を設定して `db_roles apply` したときだけ作られる。未設定の既存本番 Compose（app/mcp のみ）の動作は変わらない。ロールが存在すれば `check` が差分を検査する（出力 `admin_role: checked / absent`）。
- 導入：`python -m product_v1.migrate upgrade` → `ROMLOGGER_ADMIN_DB_PASSWORD=<24文字以上> python -m product_v1.db_roles apply`（owner の `DATABASE_URL` で実行）。管理 API コンテナの `DATABASE_URL` は `romlogger_admin` の URL にする。
- 撤去（rollback）：管理 API を停止し、owner で `REVOKE ALL ON ALL TABLES IN SCHEMA public FROM romlogger_admin; DROP OWNED BY romlogger_admin; DROP ROLE romlogger_admin;`。`v1_admin_audit` 表は監査履歴として残す（0009 の downgrade は拒否する）。残しても取り込み・MCP に影響しない。
- 注意：ロールはクラスター共通。同じクラスターの別 DB で既定名 `romlogger_admin` が存在すると、その DB の `check` でも検査対象になる（試験では一意の名前を `--admin-role` で渡す）。

## 8. サーバー設定（0.4、migration 0016）

`GET /admin/v1/settings` → `{"values": {...}, "locked": [...]}`。`POST` は変える項目だけを送り、同じ形を返す。

| 項目 | 既定 | 内容 | 優先する環境変数 |
| --- | --- | --- | --- |
| `public_url` | 空 | https の origin（http は localhost だけ）。末尾の `/` は除く | `MCP_BASE_URL`（この場合は AI 接続だけの URL） |
| `plan_delivery` | false | 許可した端末へ変更を届ける | `ROMLOGGER_ENABLE_COMMAND_CLAIM`、`ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY` |
| `announce_gzip` | true | 計測データの gzip を端末に案内する | `ROMLOGGER_ANNOUNCE_GZIP` |
| `ai_enabled` | false | AI 接続 | `MCP_BASE_URL`（MCP を環境変数で動かしている場合） |
| `ai_clients` | `chatgpt`,`claude` | 接続を許すアプリ。ほかに `local_apps`（同じ PC の loopback だけ） | 同上 |

- 空でない環境変数が優先し、`locked` に入る。変えようとすると 409 `setting_locked`。
- 422：`invalid_public_url`、`public_url_needs_https`、`invalid_value`。監査 `settings.change`。秘密値は入れない。
- `product-mcp`（`MCP_SETTINGS=db`）は数秒ごとに設定を見て、変わっていれば自分で起動し直す。

## 9. AI の権限（0.4）

- `GET /admin/v1/ai-access` → `{"local_issuer","access":[{"subject","label","disabled","roles","vehicle_ids"}]}`
- `POST /admin/v1/ai-access`：`{"subject","label"?,"roles","vehicle_ids"}` で、その人の権限を置き換える。`roles` は `reader`・`planner` だけ（`planner` には `reader` が必要）。`approver` など CLI で付けた役割は残す。
- 422：`invalid_subject`、`invalid_role`、`invalid_label`、`unknown_vehicle`。監査は `v1_admin_audit` の `ai_access.change` と、CLI と同じ `v1_mcp_grant_audit`。

## 10. 監査（`v1_admin_audit`、migration 0009）

| 列 | 内容 |
| --- | --- |
| `audit_id` | UUID |
| `at` | 時刻（DB の now()） |
| `subject_sha256` | 呼び出し主体の SHA-256。0.2 以降は assertion の `sub`（`web:<user_id>`）、0.1 の行は `access:<sub>`（メールアドレス・ユーザー名は記録しない） |
| `action` | `vehicle.create` / `vehicle.rename` / `vehicle.remove` / `vehicle.restore` / `device.revoke` / `device.rename` / `enrollment_code.issue` / `enrollment_code.revoke_pending`（W4 は `plan.*`、S12 は `display.apply`・`display.cancel`、対象は `display_request`。#164 は `logger_definition.register`・`logger_definition.remove`、対象は `logger_definition`、拒否時は `vehicle`。0.4 は `settings.change`・`ai_access.change`・`device.remote_changes`） |
| `target_kind` / `target_id` | `vehicle` / `device` / `plan_revision` 等と ID |
| `result` | `ok` または `denied:<code>` / `error:<code>` |

- 認証済みの変更操作だけを記録する（GET は記録しない）。コード・トークン・JWT・メールアドレス・表示名は記録しない。
- 行は変更・削除できない（トリガー）。管理ロールは INSERT のみ。
- 記録は業務処理の後に別トランザクションで行う。記録に失敗したら 500 `audit_failed` を返す（操作自体は完了している可能性がある。冪等な操作なので状態を確認して再実行する）。

## 11. 版の履歴

- 0.1（2026-12-21）：初版。
- 0.2（2026-12-21、W6-C #140）：認証を Cloudflare Access JWT から Web 署名の内部 assertion（§1.2）へ置換。`ROMLOGGER_ADMIN_ACCESS_AUD/ISSUER/JWKS_URL/JWKS_FILE`・`ROMLOGGER_ADMIN_OWNER_EMAILS` を廃止し `ROMLOGGER_ADMIN_WEB_ASSERTION_KEY` を追加。エンドポイント・本文・役割・監査の形は不変。
- 0.3（2026-12-22、#164）：ロガー定義XMLの登録・照会・削除（§3.5）を追加。既存のエンドポイントは不変。
- 0.4（2026-12-25）：サーバー設定（§8）、AI の権限（§9）、端末ごとの遠隔変更の許可（§4.3）を追加。既存のエンドポイントは不変。
- 0.5（2026-12-25）：車両の削除と復元（§3.4.1）、端末名（§4.4）を追加。
- 0.6（2026-12-25、#192）：車両の共有（[vehicle_access_v1 §4.2](vehicle_access_v1.md)）を追加。車両の管理者が、管理している車両について呼び出せる。
